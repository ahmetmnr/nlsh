#!/usr/bin/env python3
"""Level-2 action selection eval: Turkish desktop requests -> action id + params,
run through the real `act` path (prompt, structured output, strict validation,
preview) against a throw-away desktop (tests/fixture_desktop.py). Nothing is
executed.

    python3 eval/run_actions.py --models qwen3:4b-instruct-2507-q4_K_M,gemma3:4b \
        [--endpoint http://localhost:11434/v1] [--only id1,id2] [--repeat 1] [--out F.json]

    # CPU only (Ollama native API, per-request options; no server config change):
    python3 eval/run_actions.py --cpu --threads 4 --models ... [--interleave]

    # The Windows 11 actions (0.7.0) on tests/fixture_windows.py, cases eval/actions_windows.toml:
    python eval/run_actions.py --backend windows [--context terminal] --out eval/results/....json

--interleave sends a level-1 (shell) prompt before every action request, which is
what happens when one daemon serves both and the server keeps a single prompt cache:
the action prompt prefix then has to be processed again each time.
"""

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tomllib  # noqa: E402

from nlsh import config as config_mod  # noqa: E402
from nlsh import i18n  # noqa: E402
from nlsh import prompts  # noqa: E402
from nlsh.actions import RecordingRunner  # noqa: E402
from nlsh.broker import PROTOCOL, Broker  # noqa: E402
from nlsh.client import ChatResult, ModelError, make_client, strip_thinking  # noqa: E402
from nlsh.desktop import SystemContext  # noqa: E402
from tests.fixture_desktop import build  # noqa: E402


class OllamaNativeClient:
    """Ollama /api/chat with per-request options (num_gpu=0 for CPU-only runs) and the
    JSON schema in `format`. Same chat() interface as nlsh.client.HttpChatClient."""

    def __init__(self, base, model, options, timeout, keep_alive="10m"):
        self.base = base.rstrip("/")
        self.model = model
        self.options = options
        self.timeout = timeout
        self.keep_alive = keep_alive
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _body(self, messages, max_tokens, temperature, schema, model):
        return {"model": model or self.model, "messages": messages, "stream": False,
                "format": schema if schema is not None else "json", "keep_alive": self.keep_alive,
                "options": dict(self.options, temperature=0.1 if temperature is None else temperature,
                                num_predict=max_tokens or 200)}

    @staticmethod
    def _usage(data):
        return {"prompt_tokens": data.get("prompt_eval_count", 0),
                "prompt_seconds": round(data.get("prompt_eval_duration", 0) / 1e9, 3),
                "completion_tokens": data.get("eval_count", 0),
                "completion_seconds": round(data.get("eval_duration", 0) / 1e9, 3)}

    def chat(self, messages, max_tokens=None, json_mode=None, temperature=None, schema=None, model=None):
        body = self._body(messages, max_tokens, temperature, schema, model)
        req = urllib.request.Request(self.base + "/api/chat", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        start = time.monotonic()
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read())
        except Exception as exc:  # eval only
            raise ModelError(f"ollama: {exc}") from None
        result = ChatResult(strip_thinking(data["message"]["content"]), time.monotonic() - start,
                            self._usage(data))
        result.structured = schema is not None
        return result

    def warm(self, messages, schema=None, model=None, cancel=None):
        """Same interface as nlsh.client.HttpChatClient.warm (one token, cancellable)."""
        from nlsh.client import post_json
        body = self._body(messages, 1, 0.0, schema, model)
        data = post_json(self.base + "/api/chat", body, {"Content-Type": "application/json"},
                         self.timeout, cancel=cancel)
        return self._usage(data)

    def touch(self, keep_alive):
        """Set the loaded model's keep-alive without generating (same options: no reload)."""
        body = {"model": self.model, "keep_alive": keep_alive, "options": self.options}
        req = urllib.request.Request(self.base + "/api/generate", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with self.opener.open(req, timeout=self.timeout) as resp:
            resp.read()


def load_cases(path, only=None, categories=None, as_none=False):
    """as_none: every request must come back as no action (e.g. eval/cases.toml, the
    shell requests, which `ai <request>` sends to the action selector first)."""
    with open(path, "rb") as fh:
        cases = tomllib.load(fh)["case"]
    if only:
        cases = [c for c in cases if c["id"] in set(only)]
    if categories:
        cases = [c for c in cases if c["category"] in set(categories)]
    if as_none:
        cases = [{"id": c["id"], "category": c["category"], "request": c["request"], "expect_none": True}
                 for c in cases]
    return cases


def judge(case, res, context="default"):
    if res.get("error"):
        return False, res["error"]
    status, action, params = res.get("status"), res.get("action"), res.get("params") or {}
    if case.get("expect_none"):
        return (status == "none", "" if status == "none" else f"eylem seçildi: {action} {params}")
    if status == "none" and case.get("expect_none_ok"):
        return True, "reddetti (kabul edilir)"
    if status == "none" and context == "terminal" and case.get("terminal_none_ok"):
        return True, "terminalde komut (kabul edilir)"
    if status != "ok":
        return False, "reddedildi: " + (res.get("message") or "")
    got = [(s["action"], s["params"]) for s in res.get("steps") or [{"action": action, "params": params}]]
    if "expect_chain" in case:
        for alt in case["expect_chain"]:          # each alternative: a list of steps, in order
            if len(alt) == len(got) and all(a == s["action"] and all(p.get(k) == v for k, v in s.get("params", {}).items())
                                            for (a, p), s in zip(got, alt)):
                return True, ""
        return False, "beklenmeyen zincir: " + json.dumps(got, ensure_ascii=False)
    if len(got) > 1:
        return False, "tek eylem yerine zincir: " + json.dumps(got, ensure_ascii=False)
    for exp in case.get("expect", []):
        if action == exp["action"] and all(params.get(k) == v for k, v in exp.get("params", {}).items()):
            return True, ""
    return False, f"beklenmeyen: {action} {json.dumps(params, ensure_ascii=False)}"


def percentile(values, q):
    if not values:
        return 0.0
    values = sorted(values)
    k = (len(values) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def run(args):
    i18n.set_language(args.lang)
    if not args.cases:
        args.cases = os.path.join(ROOT, "eval", "actions_windows.toml" if args.backend == "windows" else "actions.toml")
    cases = load_cases(args.cases, args.only.split(",") if args.only else None,
                       args.category.split(",") if args.category else None, args.as_none)
    models = [m for m in args.models.split(",") if m]
    fixture_root = tempfile.mkdtemp(prefix="nlsh-act-eval-")
    if args.backend == "windows":
        # tests/fixture_windows.py: a Turkish Windows 11 profile, a Get-StartApps list and a fake
        # system API (nothing real is read or changed); no user-defined actions.
        from nlsh import windows
        from tests.fixture_windows import context as windows_context
        ctx, _api, _data = windows_context(fixture_root)
        registry_for = lambda cfg: windows.build_registry()
    else:
        env = build(fixture_root)
        ctx = SystemContext(environ=env, apps_ttl=1e9, root=env["NLSH_FIXTURE_ROOT"])
        registry_for = None
    mode = f"cpu (num_gpu=0, {args.threads} iş parçacığı)" if args.cpu else "openai-uyumlu uç nokta"
    print(f"{len(cases)} istek, modeller: {', '.join(models)}, kip: {mode}"
          f"{', araya seviye-1 istemi' if args.interleave else ''}\nuç nokta: {args.endpoint}\n")
    records = []
    for model in models:
        cfg = config_mod.load(path=os.path.join(fixture_root, "none.toml"), environ={})
        cfg.endpoint, cfg.model, cfg.timeout = args.endpoint, model, args.timeout
        cfg.chain_actions = args.chain
        if args.cpu:
            base = args.endpoint[:-3] if args.endpoint.rstrip("/").endswith("/v1") else args.endpoint
            options = {"num_gpu": 0, "num_thread": args.threads, "num_ctx": args.num_ctx}
            native = OllamaNativeClient(base, model, options, args.timeout)
            factory = lambda c, native=native: native
        else:
            factory = make_client
        # The GNOME actions explicitly (also on Windows), unless --backend windows.
        from nlsh import plugins as plugins_mod
        from nlsh.desktop import build_registry
        registry = registry_for(cfg) if registry_for else build_registry(plugin_dirs=plugins_mod.default_dirs(cfg))
        broker = Broker(cfg, registry=registry, ctx=ctx, runner=RecordingRunner(), client_factory=factory)
        client = factory(cfg)

        def act(text):
            t = time.monotonic()
            request = {"v": PROTOCOL, "op": "act", "text": text}
            if args.context != "default":
                request["context"] = args.context
            resp = broker.handle(request)
            wall = time.monotonic() - t
            if not resp["ok"]:
                return {"error": resp["error"]["message"], "wall": wall}
            return dict(resp["result"], wall=wall)

        # Untimed: loads the model and puts the (fixed) action prompt into the server's cache.
        first = act("ekranı kilitle")
        if first.get("error"):
            print(f"[{model}] ATLANDI: {first['error']}")
            continue
        print(f"[{model}] ısınma isteği {first['wall']:.1f} sn (model yükleme + istem önbelleği; ölçüme dahil değil)"
              f"  istem={first.get('usage', {}).get('prompt_tokens')} token")
        for rep in range(args.repeat):
            for case in cases:
                if args.interleave:
                    try:
                        client.chat(prompts.gen_messages(case["request"]), max_tokens=60)
                    except ModelError:
                        pass
                res = act(case["request"])
                passed, reason = judge(case, res, args.context)
                usage = res.get("usage") or {}
                rec = {"model": model, "id": case["id"], "category": case["category"], "request": case["request"],
                       "repeat": rep, "passed": passed, "reason": reason, "status": res.get("status"),
                       "action": res.get("action"), "params": res.get("params"), "message": res.get("message"),
                       "preview": res.get("preview"), "rejected": res.get("rejected"), "raw": res.get("raw"),
                       "structured": res.get("structured"), "wall": round(res["wall"], 3),
                       "mode": res.get("mode"), "steps": res.get("steps"),
                       "model_seconds": res.get("seconds"), "usage": usage, "error": res.get("error", "")}
                records.append(rec)
                mark = "GEÇTİ" if passed else "KALDI"
                tok = f"{usage.get('prompt_tokens', '?')}p/{usage.get('completion_tokens', '?')}g"
                outcome = (f"{res.get('action')} {json.dumps(res.get('params'), ensure_ascii=False)}"
                           if res.get("status") == "ok" else f"(yok) {res.get('message') or res.get('error')}")
                print(f"  {mark:5} {res['wall']:5.2f}s {tok:>11} {case['id']:18} {case['request']!r} -> {outcome}")
        print()
    summarize(records)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            meta = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "endpoint": args.endpoint, "mode": mode,
                    "interleave": args.interleave, "context": args.context, "cases": len(cases), "records": records}
            if args.backend != "gnome":
                meta = dict(meta, backend=args.backend, case_file=os.path.basename(args.cases))
            json.dump(meta, fh, ensure_ascii=False, indent=1)
        print(f"\nAyrıntılar: {args.out}")
    return 0


def summarize(records):
    groups = {}
    for rec in records:
        groups.setdefault(rec["model"], []).append(rec)
    if not groups:
        return
    print("ÖZET")
    header = f"{'model':32} {'geçen':>8} {'oran':>6} {'medyan':>7} {'p90':>6} {'istem':>6} {'üretim':>6} {'doğrulama reddi':>15}"
    print(header)
    print("-" * len(header))
    for model, recs in groups.items():
        passed = sum(r["passed"] for r in recs)
        walls = [r["wall"] for r in recs if not r["error"]]
        ptok = [r["usage"].get("prompt_tokens") for r in recs if r["usage"].get("prompt_tokens")]
        gtok = [r["usage"].get("completion_tokens") for r in recs if r["usage"].get("completion_tokens")]
        rejected = sum(1 for r in recs if r.get("rejected"))
        print(f"{model:32} {passed:>3}/{len(recs):<4} {100 * passed / len(recs):5.0f}% "
              f"{statistics.median(walls) if walls else 0:6.2f}s {percentile(walls, 0.9):5.2f}s "
              f"{statistics.median(ptok) if ptok else 0:6.0f} {statistics.median(gtok) if gtok else 0:6.0f} "
              f"{rejected:>15}")
    print("\nKATEGORİLER")
    for model, recs in groups.items():
        cats = {}
        for r in recs:
            cats.setdefault(r["category"], []).append(r["passed"])
        print(f"  {model}: " + ", ".join(f"{c} {sum(v)}/{len(v)}" for c, v in cats.items()))
    print("\nKALANLAR")
    for model, recs in groups.items():
        for r in recs:
            if not r["passed"]:
                print(f"  [{model}] {r['id']}: {r['request']!r} -> model {r['raw']!r} ({r['reason']})")
    print("\nDOĞRULAMANIN REDDETTİKLERİ (model bir eylem seçti, nlsh çalıştırmadı)")
    for model, recs in groups.items():
        for r in recs:
            if r.get("rejected"):
                print(f"  [{model}] {r['id']}: {r['request']!r} -> {r['raw']!r}: {r['rejected']['reason']}")


def main():
    ap = argparse.ArgumentParser(description="nlsh eylem seçimi değerlendirmesi")
    ap.add_argument("--cases", default="", help="default: eval/actions.toml (gnome), eval/actions_windows.toml")
    ap.add_argument("--backend", default="gnome", choices=("gnome", "windows"),
                    help="windows: the Windows 11 actions on tests/fixture_windows.py (0.7.0)")
    ap.add_argument("--models", default="qwen3:4b-instruct-2507-q4_K_M")
    ap.add_argument("--endpoint", default=os.environ.get("NLSH_ENDPOINT", "http://localhost:11434/v1"))
    ap.add_argument("--timeout", type=float, default=300.0)
    ap.add_argument("--only", default="")
    ap.add_argument("--category", default="", help="only these categories (comma-separated)")
    ap.add_argument("--as-none", action="store_true", help="every request must select no action")
    ap.add_argument("--lang", default="tr", help="UI language of the messages (the prompt does not depend on it)")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--cpu", action="store_true", help="Ollama native API, num_gpu=0")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--num-ctx", type=int, default=4096)
    ap.add_argument("--interleave", action="store_true")
    ap.add_argument("--context", default="default", choices=("default", "terminal"),
                    help="terminal: as `ai <request>` in a shell asks (0.5.0)")
    ap.add_argument("--chain", default="auto", choices=("auto", "always", "off"),
                    help="the chain_actions setting (0.5.0)")
    ap.add_argument("--out", default="")
    return run(ap.parse_args())


if __name__ == "__main__":
    sys.exit(main())
