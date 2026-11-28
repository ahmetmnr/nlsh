"""nlshd's background warm-up of the action prompt (nlsh/warmup.py) and the
per-request keep_alive, against the stub model server."""

import json
import os
import shutil
import tempfile
import threading
import time
import unittest

from nlsh import act, i18n
from nlsh.actions import RecordingRunner
from nlsh.broker import PROTOCOL, Broker
from nlsh.client import CancelToken, Cancelled, ModelError, make_client
from nlsh.desktop import SystemContext, build_registry
from nlsh.warmup import WARM_TEXT, Warmer, prompt_contexts, warm_messages
from tests.fixture_desktop import _desktop, build
from tests.helpers import free_port, make_config
from tests.stub_server import StubServer

WARM_RULE = {"stage": "act", "max_tokens": 1, "match": "", "reply": "{"}


def wait_until(predicate, seconds=5.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


class WarmupBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nlsh-warm-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = build(self.tmp)
        self.ctx = SystemContext(environ=self.env, apps_ttl=0.0)
        self.reg = build_registry()
        self.logs = []

    def stub(self, rules=(), **kw):
        stub = StubServer(list(rules) + [WARM_RULE], **kw).__enter__()
        self.addCleanup(stub.__exit__, None, None, None)
        return stub

    def warmer(self, stub_or_url, **kw):
        url = stub_or_url if isinstance(stub_or_url, str) else stub_or_url.url
        self.cfg = make_config(endpoint=url)
        opts = dict(idle_delay=0.1, poll=3600.0, log=self.logs.append)
        opts.update(kw)
        w = Warmer(self.cfg, self.reg, self.ctx, **opts)
        self.addCleanup(w.stop)
        return w

    def warm_requests(self, stub):
        return [r["body"] for r in stub.requests if r["body"].get("max_tokens") == 1]


class WarmupTest(WarmupBase):
    def test_warm_up_sends_the_exact_action_prefix_and_one_token(self):
        stub = self.stub()
        w = self.warmer(stub)
        self.assertEqual(w.warm_now("deneme"), "done")
        (body,) = self.warm_requests(stub)
        real = act.messages("wifi'yi kapat", self.reg, self.ctx)
        self.assertEqual(body["messages"][:-1], real[:-1])          # the cacheable prefix, byte for byte
        self.assertEqual(body["messages"][-1], {"role": "user", "content": WARM_TEXT})
        self.assertEqual(body["max_tokens"], 1)
        self.assertEqual(body["keep_alive"], "30m")
        self.assertEqual(body["response_format"]["type"], "json_schema")
        self.assertEqual(body["model"], "stub-model")
        self.assertTrue(any("ısıtıldı" in line for line in self.logs), self.logs)
        self.assertEqual(warm_messages(self.reg, self.ctx), body["messages"])

    def test_a_request_cancels_the_warm_up_in_flight(self):
        stub = self.stub([{"stage": "act", "max_tokens": 1, "match": "", "reply": "{", "delay": 5}])
        w = self.warmer(stub)
        out = {}
        th = threading.Thread(target=lambda: out.setdefault("r", w.warm_now("yavaş")))
        th.start()
        self.assertTrue(wait_until(lambda: self.warm_requests(stub)))
        started = time.monotonic()
        w.request_started("suggest")          # a shell suggestion arrives
        th.join(3)
        self.assertFalse(th.is_alive())
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertEqual(out["r"], "cancelled")
        self.assertEqual(w.stats["cancelled"], 1)
        w.request_finished("suggest", True)

    def test_background_loop_waits_for_idle_and_does_not_repeat(self):
        stub = self.stub()
        w = self.warmer(stub, idle_delay=0.3).start()
        w.request_started("suggest")
        self.assertEqual(w.trigger("başlangıç"), "queued")
        time.sleep(0.6)
        self.assertEqual(self.warm_requests(stub), [])               # busy: nothing sent
        w.request_finished("suggest", True)
        self.assertTrue(wait_until(lambda: w.stats["done"] == 1))
        self.assertEqual(w.trigger("pencere"), "warm")               # fresh: not sent again
        time.sleep(0.4)
        self.assertEqual(len(self.warm_requests(stub)), 1)

    def test_an_act_request_counts_as_warm(self):
        stub = self.stub()
        w = self.warmer(stub)
        w.request_started("act")
        w.request_finished("act", True, model="stub-model")
        self.assertEqual(w.trigger("pencere"), "warm")
        w.request_started("act")
        w.request_finished("act", True, model="başka-model")          # another model's prefix
        self.assertEqual(w.trigger("pencere"), "warm")               # unchanged
        self.assertEqual(self.warm_requests(stub), [])

    def test_gives_up_after_repeated_interruptions(self):
        stub = self.stub([{"stage": "act", "max_tokens": 1, "match": "", "reply": "{", "delay": 5}])
        w = self.warmer(stub, idle_delay=0.05, max_attempts=2).start()
        w.trigger("başlangıç")
        for _ in range(2):
            n = len(self.warm_requests(stub))
            self.assertTrue(wait_until(lambda: len(self.warm_requests(stub)) > n))
            w.request_started("suggest")
            w.request_finished("suggest", True)
        self.assertTrue(wait_until(lambda: w.stats["cancelled"] == 2))
        time.sleep(0.4)
        self.assertEqual(len(self.warm_requests(stub)), 2)
        self.assertTrue(any("bırakıldı" in line for line in self.logs), self.logs)

    def add_app(self):
        apps = os.path.join(self.tmp, "usr-share", "applications")
        with open(os.path.join(apps, "org.gnome.Maps.desktop"), "w", encoding="utf-8") as fh:
            fh.write(_desktop("Maps", "Haritalar", "", "", "gnome-maps"))

    def test_app_list_change_rewarms_while_the_model_is_loaded(self):
        stub = self.stub(ollama=True, loaded=["stub-model"])
        w = self.warmer(stub, idle_delay=0.05, poll=0.1).start()
        w.trigger("başlangıç")
        self.assertTrue(wait_until(lambda: w.stats["done"] == 1))
        self.add_app()
        self.assertTrue(wait_until(lambda: w.stats["done"] == 2))
        self.assertIn("Haritalar", self.warm_requests(stub)[-1]["messages"][0]["content"])
        self.assertTrue(any("uygulama listesi değişti" in line for line in self.logs), self.logs)

    def test_app_list_change_never_loads_an_unloaded_model(self):
        stub = self.stub(ollama=True, loaded=[])          # Ollama already unloaded it
        w = self.warmer(stub, idle_delay=0.05, poll=0.1).start()
        w.trigger("başlangıç")
        self.assertTrue(wait_until(lambda: w.stats["done"] == 1))
        self.add_app()
        time.sleep(0.6)
        self.assertEqual(w.stats["done"], 1)

    def test_log_lines_in_english_and_turkish(self):
        stub = self.stub()
        w = self.warmer(stub)
        with i18n.use("en"):
            self.assertEqual(w.warm_now("test"), "done")
        self.assertRegex(self.logs[-1], r"^action prompt warmed up \(test\): \d+\.\d s")
        with i18n.use("tr"):
            self.assertEqual(w.warm_now("deneme"), "done")
        self.assertRegex(self.logs[-1], r"^eylem istemi ısıtıldı \(deneme\): \d+\.\d sn")
        down = self.warmer(f"http://127.0.0.1:{free_port()}/v1")
        with i18n.use("en"):
            self.assertTrue(down.warm_now("test").startswith("failed:"))
        self.assertTrue(self.logs[-1].startswith("could not warm up the action prompt (test): "), self.logs)

    def test_failure_is_logged_once(self):
        w = self.warmer(f"http://127.0.0.1:{free_port()}/v1")
        self.assertTrue(w.warm_now("a").startswith("failed:"))
        self.assertTrue(w.warm_now("b").startswith("failed:"))
        failures = [line for line in self.logs if "ısıtılamadı" in line]
        self.assertEqual(len(failures), 1, self.logs)
        self.assertIn("nlsh setup", failures[0])

    def test_broker_hooks_and_warm_op(self):
        stub = self.stub([{"stage": "act", "match": "wifi", "reply": {"action": "wifi_set", "params": {"on": False}}}])
        cfg = make_config(endpoint=stub.url)
        broker = Broker(cfg, registry=self.reg, ctx=self.ctx, runner=RecordingRunner())
        self.assertEqual(broker.handle({"v": PROTOCOL, "op": "warm"})["result"], {"state": "off"})
        w = Warmer(cfg, self.reg, self.ctx, idle_delay=0.05, poll=3600.0, log=self.logs.append)
        self.addCleanup(w.stop)
        broker.warmer = w
        res = broker.handle({"v": PROTOCOL, "op": "act", "text": "wifi'yi kapat"})
        self.assertEqual(res["result"]["status"], "ok")
        self.assertEqual(w._busy, 0)
        self.assertEqual(broker.handle({"v": PROTOCOL, "op": "warm"})["result"], {"state": "warm"})


class ContextWarmupTest(WarmupBase):
    """0.5.0: one warmer, several action prompts (nlsh/act.py contexts)."""

    BOTH = (act.DEFAULT, act.TERMINAL)

    def note_mode(self):
        """act.TERMINAL_MODE = "note" for this test (the terminal prompt differs), restored after."""
        old = act.TERMINAL_MODE
        act.TERMINAL_MODE = "note"
        self.addCleanup(setattr, act, "TERMINAL_MODE", old)

    def test_warm_now_sends_one_request_per_context(self):
        self.note_mode()
        stub = self.stub()
        w = self.warmer(stub, contexts=self.BOTH)
        with i18n.use("en"):
            self.assertEqual(w.warm_now("test"), "done")
        default, terminal = self.warm_requests(stub)
        self.assertEqual(default["messages"], warm_messages(self.reg, self.ctx))
        self.assertEqual(terminal["messages"], warm_messages(self.reg, self.ctx, act.TERMINAL))
        # Only the end of the system prompt differs: the terminal note.
        self.assertEqual(terminal["messages"][0]["content"], default["messages"][0]["content"] + act.TERMINAL_NOTE)
        self.assertEqual(terminal["messages"][1:], default["messages"][1:])
        self.assertEqual(default["messages"][:-1], act.messages("x", self.reg, self.ctx)[:-1])
        self.assertEqual(terminal["messages"][:-1], act.messages("x", self.reg, self.ctx, act.TERMINAL)[:-1])
        self.assertEqual(w.stats["done"], 2)
        self.assertTrue(self.logs[-1].startswith("action prompt warmed up (test; terminal prompt): "), self.logs)
        self.assertTrue(self.logs[-2].startswith("action prompt warmed up (test): "), self.logs)

    def test_trigger_warms_only_the_contexts_asked_for(self):
        self.note_mode()
        stub = self.stub()
        w = self.warmer(stub, contexts=self.BOTH, idle_delay=0.05).start()
        self.assertEqual(w.trigger("pencere", contexts=(act.DEFAULT,)), "queued")
        self.assertTrue(wait_until(lambda: w.stats["done"] == 1))
        time.sleep(0.3)
        (body,) = self.warm_requests(stub)
        self.assertEqual(body["messages"], warm_messages(self.reg, self.ctx))      # no terminal note
        self.assertEqual(w.trigger("pencere", contexts=(act.DEFAULT,)), "warm")
        self.assertEqual(w.trigger("başlangıç"), "queued")                      # all: the terminal one is cold
        self.assertTrue(wait_until(lambda: w.stats["done"] == 2))
        time.sleep(0.3)
        bodies = self.warm_requests(stub)
        self.assertEqual(len(bodies), 2)                                        # the default one is not resent
        self.assertTrue(bodies[1]["messages"][0]["content"].endswith(act.TERMINAL_NOTE))
        self.assertEqual(w.trigger("pencere"), "warm")

    def test_an_act_request_marks_only_its_own_context(self):
        self.note_mode()
        stub = self.stub()
        w = self.warmer(stub, contexts=self.BOTH)
        w.request_started("act")
        w.request_finished("act", True, model="stub-model", context=act.TERMINAL)
        self.assertEqual(w.trigger("pencere", contexts=(act.TERMINAL,)), "warm")
        self.assertEqual(w.trigger("pencere", contexts=(act.DEFAULT,)), "queued")
        self.assertEqual(self.warm_requests(stub), [])                           # the loop is not running
        w2 = self.warmer(stub)                                                   # default context only
        w2.request_started("act")
        w2.request_finished("act", True, model="stub-model", context=act.TERMINAL)   # not one of its prompts
        self.assertEqual(w2.trigger("pencere"), "queued")
        w2.request_started("act")
        w2.request_finished("act", True, model="stub-model")                    # no context: the default one
        self.assertEqual(w2.trigger("pencere"), "warm")

    def test_rules_mode_keeps_one_prompt(self):
        self.assertEqual(act.TERMINAL_MODE, "rules")                             # the shipped default
        self.assertEqual(act.prefix_messages(self.reg, self.ctx, context=act.TERMINAL),
                         act.prefix_messages(self.reg, self.ctx))
        self.assertEqual(act.fingerprint(self.reg, self.ctx, "m", act.TERMINAL), act.fingerprint(self.reg, self.ctx, "m"))
        self.assertEqual(warm_messages(self.reg, self.ctx, act.TERMINAL), warm_messages(self.reg, self.ctx))
        # Byte for byte the 0.4.0 prefix: the system prompt, then the few-shot turns.
        old = [{"role": "system", "content": act.system_prompt(self.reg, self.ctx)}]
        for request, reply in act.EXAMPLES:
            old += [{"role": "user", "content": request},
                    {"role": "assistant", "content": json.dumps(reply, ensure_ascii=False)}]
        self.assertEqual(json.dumps(act.prefix_messages(self.reg, self.ctx), ensure_ascii=False),
                         json.dumps(old, ensure_ascii=False))
        self.assertNotIn(act.TERMINAL_NOTE.strip(), old[0]["content"])
        self.assertNotIn(act.CHAIN_NOTE.strip(), old[0]["content"])

    def test_nlshd_warms_one_prompt_unless_the_terminal_note_is_on(self):
        self.assertEqual(prompt_contexts(), (act.DEFAULT,))
        self.note_mode()
        self.assertEqual(prompt_contexts(), (act.DEFAULT, act.TERMINAL))

    def test_a_terminal_request_warms_the_shared_prompt(self):
        """In "rules" mode `ai <sentence>` sends the window's prompt: the broker reports it as
        the default context, so opening the window does not warm the same prompt again."""
        stub = self.stub([{"stage": "act", "match": "wifi", "reply": {"action": "wifi_set", "params": {"on": False}}}])
        cfg = make_config(endpoint=stub.url)
        broker = Broker(cfg, registry=self.reg, ctx=self.ctx, runner=RecordingRunner())
        w = Warmer(cfg, self.reg, self.ctx, idle_delay=0.05, poll=3600.0, log=self.logs.append,
                   contexts=prompt_contexts())
        self.addCleanup(w.stop)
        broker.warmer = w
        res = broker.handle({"v": PROTOCOL, "op": "act", "text": "wifi'yi kapat", "context": "terminal"})
        self.assertEqual(res["result"]["status"], "ok", res)
        self.assertEqual(broker.handle({"v": PROTOCOL, "op": "warm"})["result"], {"state": "warm"})
        self.assertEqual(self.warm_requests(stub), [])


class KeepAliveTest(unittest.TestCase):
    def chat(self, stub, **cfg):
        make_client(make_config(endpoint=stub.url, **cfg)).chat([{"role": "user", "content": "x"}])
        return stub.requests[-1]["body"]

    def test_keep_alive_is_sent_per_request(self):
        with StubServer() as stub:
            self.assertEqual(self.chat(stub)["keep_alive"], "30m")
            self.assertEqual(self.chat(stub, keep_alive="300")["keep_alive"], 300)
            self.assertNotIn("keep_alive", self.chat(stub, keep_alive=""))

    def test_server_refusing_keep_alive_gets_requests_without_it(self):
        from nlsh import client
        self.addCleanup(client._NO_KEEP_ALIVE.clear)       # ports get reused by later stubs
        with StubServer([{"match": "", "reply": "{}", "reject_keep_alive": True}]) as stub:
            self.chat(stub)
            bodies = [r["body"] for r in stub.requests]
            self.assertEqual(["keep_alive" in b for b in bodies], [True, False])
            self.chat(stub)                     # remembered for this server
            self.assertNotIn("keep_alive", stub.requests[-1]["body"])

    def test_cancel_token_before_connect(self):
        token = CancelToken()
        token.cancel()
        with StubServer() as stub:
            with self.assertRaises(Cancelled):
                make_client(make_config(endpoint=stub.url)).warm([{"role": "user", "content": "x"}], cancel=token)

    def test_warm_maps_errors_to_model_error(self):
        cfg = make_config(endpoint=f"http://127.0.0.1:{free_port()}/v1")
        with self.assertRaises(ModelError):
            make_client(cfg).warm([{"role": "user", "content": "x"}])
        with StubServer() as stub:
            with self.assertRaises(ModelError) as ctx:
                make_client(make_config(endpoint=stub.url, model="yok:1b")).warm([{"role": "user", "content": "x"}])
            self.assertIn("Model kurulu değil", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
