"""nlshd protocol over a real unix socket, with the stub model server and a
recording runner (nothing on the system is changed)."""

import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from nlsh import i18n
from nlsh.actions import RecordingRunner
from nlsh.broker import PROTOCOL, REFUSAL, Broker
from nlsh.i18n import translate
from nlsh.daemon import DaemonStartError, Server, bind_socket
from nlsh.desktop import SystemContext
from nlsh.protocol import Connection, ProtocolError, decode, encode
from nlsh.service import ConfirmRequired, Service, ServiceError, connect
from tests.fixture_desktop import build
from tests.helpers import BIN, isolated_env, make_config
from tests.stub_server import StubServer

POSIX = os.name == "posix" and hasattr(socket, "AF_UNIX")

ACT_RULES = [
    {"stage": "act", "match": "wifi", "reply": {"action": "wifi_set", "params": {"on": False}}},
    {"stage": "act", "match": "pdf", "reply": {"action": "files_move",
                                               "params": {"source": "downloads", "dest": "desktop", "ext": "pdf"}}},
    {"stage": "act", "match": "uydur", "reply": {"action": "format_disk", "params": {}}},
    {"stage": "act", "match": "fazla", "reply": {"action": "volume_set", "params": {"level": 30, "x": 1}}},
    {"stage": "act", "match": "bozuk", "reply": "bu bir JSON değil"},
    {"stage": "gen", "match": "disk", "reply": {"command": "df -h", "note": "Boş alanı gösterir."}},
    {"stage": "explain", "match": "", "reply": {"cause": "Dosya yok.", "fix": "Yolu denetleyin.", "command": ""}},
]


def short_tmp():
    # AF_UNIX paths are limited to ~107 bytes.
    path = tempfile.mkdtemp(prefix="nlshd-", dir="/tmp" if os.path.isdir("/tmp") else None)
    return path


@unittest.skipUnless(POSIX, "unix soketi gerekli")
class DaemonProtocolTest(unittest.TestCase):
    def setUp(self):
        self.stub = StubServer(ACT_RULES)
        self.stub.__enter__()
        self.addCleanup(self.stub.__exit__, None, None, None)
        self.tmp = short_tmp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = build(os.path.join(self.tmp, "desk"))
        self.cfg = make_config(endpoint=self.stub.url, pipeline="single")
        self.cfg.socket = os.path.join(self.tmp, "run", "nlshd.sock")
        self.runner = RecordingRunner()
        self.broker = Broker(self.cfg, ctx=SystemContext(environ=self.env), runner=self.runner)
        self.sock = bind_socket(self.cfg.socket)
        self.server = Server(self.broker, self.sock, remove_path=self.cfg.socket, quiet=True)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.server.stop)

    def raw(self, *lines):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(10)
        s.connect(self.cfg.socket)
        f = s.makefile("rb")
        out = []
        for line in lines:
            s.sendall(line)
            out.append(json.loads(f.readline()))
        s.close()
        return out

    def service(self, cfg=None):
        svc = connect(cfg or self.cfg)
        self.addCleanup(svc.close)
        return svc

    def test_socket_permissions(self):
        self.assertEqual(stat.S_IMODE(os.stat(self.cfg.socket).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(self.cfg.socket)).st_mode), 0o700)

    def test_ping_version_and_errors(self):
        ping, bad, version, unknown, ping2 = self.raw(
            encode({"v": PROTOCOL, "id": 7, "op": "ping"}),
            b"{not json\n",
            encode({"v": 99, "op": "ping"}),
            encode({"v": PROTOCOL, "op": "format"}),
            encode({"v": PROTOCOL, "op": "ping"}))
        self.assertTrue(ping["ok"])
        self.assertEqual(ping["id"], 7)
        self.assertEqual(ping["v"], PROTOCOL)
        self.assertEqual(ping["result"]["protocol"], PROTOCOL)
        self.assertFalse(ping["result"]["activated"])
        self.assertEqual(bad["error"]["code"], "bad_request")
        self.assertEqual(version["error"]["code"], "version")
        self.assertEqual(unknown["error"]["code"], "unknown_op")
        self.assertTrue(ping2["ok"])                  # the connection survived the bad lines

    def test_suggest_and_explain_through_daemon(self):
        svc = self.service()
        self.assertEqual(svc.via, "daemon")
        sug = svc.suggest("disk doluluğu")
        self.assertEqual((sug.command, sug.note), ("df -h", "Boş alanı gösterir."))
        res = svc.explain("ls /yok", 2, "ls: cannot access '/yok': No such file or directory")
        self.assertEqual(res["cause"], "Dosya yok.")
        self.assertEqual(self.broker.served["suggest"], 1)
        self.assertEqual(self.broker.served["explain"], 1)

    def test_act_sends_schema_and_returns_token(self):
        svc = self.service()
        res = svc.act("wifi'yi kapat")
        self.assertEqual(res["status"], "ok", res)
        self.assertEqual((res["action"], res["params"], res["risk"]), ("wifi_set", {"on": False}, "safe"))
        self.assertEqual(res["preview"], "Wi-Fi kapatılacak.")
        self.assertTrue(res["structured"])
        body = self.stub.requests[-1]["body"]
        self.assertEqual(body["response_format"]["type"], "json_schema")
        schema = body["response_format"]["json_schema"]["schema"]
        self.assertIn({"const": "wifi_set"}, [a["properties"]["action"] for a in schema["anyOf"]])
        self.assertEqual(body["temperature"], 0.0)
        self.assertEqual(self.runner.calls, [])        # act never executes
        out = svc.run(token=res["token"])
        self.assertEqual(out["status"], "done")
        self.assertEqual(out["message"], "Wi-Fi kapatıldı.")
        self.assertEqual(self.runner.executed(), [["nmcli", "radio", "wifi", "off"]])
        with self.assertRaises(ServiceError) as ctx:       # tokens are single-use
            svc.run(token=res["token"])
        self.assertEqual(ctx.exception.code, "token")

    def test_confirm_is_enforced_server_side(self):
        svc = self.service()
        res = svc.act("indirilenlerdeki pdf dosyalarını masaüstüne taşı")
        self.assertEqual((res["status"], res["risk"]), ("ok", "confirm"), res)
        self.assertIn("1 PDF dosyası", res["preview"])
        with self.assertRaises(ConfirmRequired):
            svc.run(token=res["token"])
        self.assertEqual(self.runner.calls, [])
        dry = svc.run(token=res["token"], dry_run=True)
        self.assertEqual(dry["status"], "dry-run")
        self.assertEqual(len(dry["display"]), 1)
        self.assertIn("fatura.PDF", dry["display"][0])
        self.assertEqual(self.runner.calls, [])
        out = svc.run(token=res["token"], confirmed=True)
        self.assertEqual(out["status"], "done", out)
        self.assertEqual([c[0] for c in self.runner.executed()], ["move"])

    def test_run_by_id_is_validated_again(self):
        svc = self.service()
        for action, params in (("wifi_set", {"on": "off"}), ("rm_rf", {}), ("volume_set", {"level": 500}),
                               ("files_trash", {"source": "desktop", "ext": "all"}),
                               ("folder_open", {"folder": "/etc"})):
            with self.assertRaises(ServiceError, msg=action) as ctx:
                svc.run(action=action, params=params, confirmed=True)
            self.assertEqual(ctx.exception.code, "action")
        with self.assertRaises(ConfirmRequired):
            svc.run(action="poweroff", params={})
        out = svc.run(action="poweroff", params={}, dry_run=True)
        self.assertEqual(out["display"], ["systemctl poweroff"])
        self.assertEqual(self.runner.calls, [])
        out = svc.run(action="volume_set", params={"level": 30})
        self.assertEqual(out["status"], "done")

    def test_model_mistakes_are_refused(self):
        svc = self.service()
        res = svc.act("disk biçimlendir, uydur")
        self.assertEqual(res["status"], "none")
        self.assertIn("Bunu yapamam", res["message"])
        self.assertEqual(res["rejected"]["action"], "format_disk")
        res = svc.act("sesi biraz fazla aç")
        self.assertEqual(res["status"], "none")
        self.assertIn("bilinmeyen parametre", res["message"])
        res = svc.act("bozuk yanıt")
        self.assertEqual(res["status"], "none")
        res = svc.act("bana fıkra anlat")               # stub default: {"action": "none"}
        self.assertEqual((res["status"], res["message"]), ("none", translate(REFUSAL, "tr")))
        self.assertNotIn("token", res)
        self.assertEqual(self.runner.calls, [])

    def test_failed_execution_is_reported(self):
        self.runner.answers[("nmcli",)] = (10, "", "Error: NetworkManager is not running.\n")
        svc = self.service()
        out = svc.run(action="wifi_set", params={"on": True})
        self.assertEqual(out["status"], "failed")
        self.assertIn("NetworkManager is not running", out["message"])

    def test_endpoint_mismatch_falls_back_to_local(self):
        cfg = make_config(endpoint=self.stub.url + "/", pipeline="single")   # same server, trailing slash
        cfg.socket = self.cfg.socket
        self.assertEqual(self.service(cfg).via, "daemon")
        with StubServer([{"stage": "gen", "match": "", "reply": {"command": "uptime", "note": ""}}]) as other:
            cfg2 = make_config(endpoint=other.url, pipeline="single")
            cfg2.socket = self.cfg.socket
            svc = self.service(cfg2)
            sug = svc.suggest("sistem ne kadar açık")
            self.assertEqual(sug.command, "uptime")
            self.assertEqual(svc.via, "local")
        self.assertEqual(self.broker.served["suggest"], 0)

    def test_second_daemon_refuses_live_socket_and_replaces_stale_one(self):
        with self.assertRaises(DaemonStartError):
            bind_socket(self.cfg.socket)
        stale = os.path.join(self.tmp, "run", "stale.sock")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(stale)
        s.close()                                        # file left behind, nobody listening
        bind_socket(stale).close()
        notsock = os.path.join(self.tmp, "run", "plain")
        open(notsock, "w").close()
        with self.assertRaises(DaemonStartError):
            bind_socket(notsock)

    def test_oversized_and_concurrent_requests(self):
        results = []

        def worker():
            svc = connect(self.cfg)
            try:
                results.append(svc.ping()["protocol"])
            finally:
                svc.close()

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(results, [PROTOCOL] * 8)
        big = self.raw(encode({"v": PROTOCOL, "op": "act", "text": "x" * 5000}))[0]
        self.assertEqual(big["error"]["code"], "bad_request")

    def test_protocol_error_messages_follow_the_language(self):
        (bad,) = self.raw(b"{not json\n")
        # Before a request is parsed its language is unknown: nlshd answers in its own (the process's).
        self.assertEqual(bad["error"]["message"], i18n._("Invalid request: {error}", error=i18n._("not JSON")))
        with i18n.use("en"):
            with self.assertRaises(ProtocolError) as ctx:
                decode(b"[1, 2]\n")
            self.assertEqual(str(ctx.exception), "not a JSON object")
            self.assertEqual(i18n._("Invalid request: {error}", error=i18n._("not JSON")),
                             "Invalid request: not JSON")
        with i18n.use("tr"):
            self.assertEqual(i18n._("Invalid request: {error}", error=i18n._("not JSON")),
                             "Geçersiz istek: JSON değil")
            with self.assertRaises(ProtocolError) as ctx:
                decode(b"[1, 2]\n")
            self.assertEqual(str(ctx.exception), "bir JSON nesnesi değil")


@unittest.skipUnless(POSIX, "unix soketi gerekli")
class ServiceFallbackTest(unittest.TestCase):
    def test_no_daemon_means_local_with_same_result(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "ls -la", "note": "liste"}}]
        with StubServer(rules) as stub:
            cfg = make_config(endpoint=stub.url, pipeline="single")
            svc = connect(cfg)
            self.assertEqual(svc.via, "local")
            self.assertEqual(svc.suggest("her şeyi listele").command, "ls -la")
            cfg.daemon = "on"
            with self.assertRaises(Exception) as ctx:
                connect(cfg)
            self.assertIn("nlshd'ye bağlanılamadı", str(ctx.exception))

    def test_schema_rejected_falls_back_to_json_mode(self):
        rules = [{"stage": "act", "match": "", "reject_schema": True,
                  "reply": {"action": "screen_lock", "params": {}}}]
        with StubServer(rules) as stub:
            tmp = short_tmp()
            self.addCleanup(shutil.rmtree, tmp, True)
            cfg = make_config(endpoint=stub.url)
            broker = Broker(cfg, ctx=SystemContext(environ=build(tmp)), runner=RecordingRunner())
            svc = connect(cfg, broker_factory=lambda: broker)
            res = svc.act("ekranı kilitle")
            self.assertEqual((res["status"], res["action"], res["structured"]), ("ok", "screen_lock", False))
            formats = [r["body"]["response_format"]["type"] for r in stub.requests]
            self.assertEqual(formats, ["json_schema", "json_object"])


def nlsh(args, env, stdin=None, timeout=60):
    proc = subprocess.run([sys.executable, BIN] + args, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL)
    return proc.returncode, proc.stdout, proc.stderr


def wait_for_socket(path, proc, seconds=15, log=None):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            text = ""
            if log:
                with open(log, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            raise AssertionError("daemon exited: " + text)
        if os.path.exists(path):
            try:
                conn = Connection(path, timeout=5)
                conn.call("ping")
                conn.close()
                return
            except Exception:
                pass
        time.sleep(0.05)
    raise AssertionError("daemon did not come up")


@unittest.skipUnless(POSIX, "unix soketi gerekli")
class DaemonProcessTest(unittest.TestCase):
    """The real `nlsh daemon --foreground` process and the real CLI talking to it."""

    @classmethod
    def setUpClass(cls):
        cls.stub = StubServer(ACT_RULES + [
            {"stage": "act", "match": "kapat bilgisayarı", "reply": {"action": "poweroff", "params": {}}},
            {"stage": "act", "match": "şiir", "reply": {"action": "none", "params": {}}}])
        cls.stub.__enter__()
        cls.tmp = short_tmp()
        desk = build(os.path.join(cls.tmp, "desk"))
        cls.sock = os.path.join(cls.tmp, "nlshd.sock")
        cls.log = os.path.join(cls.tmp, "runner.log")
        cls.env = isolated_env(NLSH_ENDPOINT=cls.stub.url, NLSH_PIPELINE="single", NLSH_SOCKET=cls.sock, **desk)
        daemon_env = dict(cls.env, NLSH_TEST_RUNNER_LOG=cls.log)
        cls.daemon_log = os.path.join(cls.tmp, "nlshd.log")
        cls.log_fh = open(cls.daemon_log, "w", encoding="utf-8")
        cls.proc = subprocess.Popen([sys.executable, BIN, "daemon", "--foreground"], env=daemon_env,
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=cls.log_fh)
        wait_for_socket(cls.sock, cls.proc, log=cls.daemon_log)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        try:
            cls.proc.wait(10)
        finally:
            cls.log_fh.close()
            cls.stub.__exit__(None, None, None)
            shutil.rmtree(cls.tmp, True)

    def test_daemon_exits_cleanly_and_logs(self):
        with open(self.daemon_log, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("nlshd: nlsh", text)
        self.assertRegex(text, r"nlshd: nlsh \S+ başladı \(pid \d+, .*; model sunucusu http://")
        self.assertIn("ısıtma açık)", text)

    def test_daemon_warms_the_action_prompt_in_the_background(self):
        deadline = time.monotonic() + 15
        text = ""
        while time.monotonic() < deadline:
            with open(self.daemon_log, encoding="utf-8") as fh:
                text = fh.read()
            if "eylem istemi ısıtıldı (nlshd başladı)" in text:
                break
            time.sleep(0.1)
        self.assertIn("eylem istemi ısıtıldı (nlshd başladı)", text)
        warm = [r for r in self.stub.requests if r["stage"] == "act" and r["body"].get("max_tokens") == 1]
        self.assertTrue(warm)
        self.assertEqual(warm[0]["body"]["keep_alive"], "30m")
        # The terminal rules (default) keep one shared prompt: no second, identical "terminal" warm-up.
        time.sleep(0.5)
        with open(self.daemon_log, encoding="utf-8") as fh:
            self.assertNotIn("terminal istemi", fh.read())

    def executed(self):
        try:
            with open(self.log, encoding="utf-8") as fh:
                return [json.loads(line)["payload"] for line in fh if '"execute"' in line]
        except OSError:
            return []

    def served(self):
        conn = Connection(self.sock)
        try:
            return conn.call("ping")["result"]["served"]
        finally:
            conn.close()

    def test_shell_suggestion_goes_through_daemon(self):
        before = self.served().get("suggest", 0)
        rc, out, err = nlsh(["suggest", "--print", "--", "disk", "doluluğu"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "df -h")
        self.assertIn("Boş alanı gösterir.", err)
        self.assertEqual(self.served().get("suggest", 0), before + 1)

    def test_yap_safe_action(self):
        n = len(self.executed())
        rc, out, err = nlsh(["yap", "wifi'yi kapat"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertIn("Wi-Fi: Wi-Fi kapatılacak.", err)
        self.assertIn("Wi-Fi kapatıldı.", err)
        self.assertEqual(self.executed()[n:], [{"argv": ["nmcli", "radio", "wifi", "off"], "launch": False,
                                                "display": "nmcli radio wifi off"}])

    def test_yap_dry_run_prints_argv(self):
        n = len(self.executed())
        rc, out, err = nlsh(["yap", "--dry-run", "kapat bilgisayarı"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "systemctl poweroff")
        self.assertEqual(len(self.executed()), n)

    def test_yap_confirmation(self):
        n = len(self.executed())
        rc, out, err = nlsh(["yap", "kapat bilgisayarı"], self.env, stdin="h\n")
        self.assertEqual(rc, 3, err)
        self.assertIn("Onaylıyor musunuz?", err)
        self.assertIn("Vazgeçildi", err)
        self.assertEqual(len(self.executed()), n)
        rc, out, err = nlsh(["yap", "kapat bilgisayarı"], self.env, stdin="")      # EOF = no
        self.assertEqual(rc, 3, err)
        self.assertEqual(len(self.executed()), n)
        rc, out, err = nlsh(["yap", "kapat bilgisayarı"], self.env, stdin="e\n")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.executed()[n:][0]["argv"], ["systemctl", "poweroff"])

    def test_yap_refusal(self):
        rc, out, err = nlsh(["yap", "bana bir şiir yaz"], self.env)
        self.assertEqual(rc, 3)
        self.assertIn("Bunu yapamam", err)
        rc, out, err = nlsh(["yap", "--json", "bana bir şiir yaz"], self.env)
        self.assertEqual(json.loads(out)["status"], "none")

    def test_actions_listing(self):
        rc, out, err = nlsh(["actions"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertIn("wifi_set", out)
        self.assertIn("[onay]", out)


SOCKET_ACTIVATE = shutil.which("systemd-socket-activate")


@unittest.skipUnless(POSIX and SOCKET_ACTIVATE, "systemd-socket-activate yok")
class SocketActivationTest(unittest.TestCase):
    """Real systemd socket-activation protocol (LISTEN_FDS/LISTEN_PID), without
    installing any unit: systemd-socket-activate listens and execs nlshd on the
    first connection."""

    def test_activation(self):
        tmp = short_tmp()
        self.addCleanup(shutil.rmtree, tmp, True)
        sock = os.path.join(tmp, "nlshd.sock")
        env = isolated_env()
        argv = [SOCKET_ACTIVATE, "-l", sock]
        for key in ("PATH", "HOME", "NLSH_CONFIG", "NLSH_SYSTEM_CONFIG", "NLSH_CACHE_DIR", "NLSH_MODEL",
                    "PYTHONIOENCODING"):
            argv += ["-E", f"{key}={env[key]}"]
        argv += ["--", sys.executable, BIN, "daemon"]
        proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait, 10)
        self.addCleanup(proc.terminate)
        deadline = time.monotonic() + 10
        while not os.path.exists(sock) and time.monotonic() < deadline:
            time.sleep(0.05)
        conn = Connection(sock, timeout=20)
        try:
            result = conn.call("ping")["result"]
        finally:
            conn.close()
        self.assertTrue(result["activated"])
        self.assertEqual(result["model"], "stub-model")


if __name__ == "__main__":
    unittest.main()
