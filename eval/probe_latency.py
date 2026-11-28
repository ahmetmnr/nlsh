#!/usr/bin/env python3
"""CPU latency of desktop-action selection with and without the server's prompt
cache, through the real `act` code (prompt, schema, validation) and, when
available, the real nlshd warm-up (nlsh/warmup.py).

Ollama native API with per-request options {"num_gpu": 0, "num_thread": N}
(no server configuration change). "cold" = the action prompt gets a unique
first line, so nothing of it can come from the cache while the model is
already loaded; that is what happens after Ollama unloaded the model and
reloaded it, after the app list changed (partly) or after other prompts
pushed it out of the cache.

    python3 eval/probe_latency.py --endpoint http://localhost:11434 \
        --model qwen3:4b-instruct-2507-q4_K_M [--threads 4] [--repeat 2] [--out F.json]
"""

import argparse
import json
import os
import sys
import tempfile
import threading
import time
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "eval"))

from nlsh import act  # noqa: E402
from nlsh import config as config_mod  # noqa: E402
from nlsh.actions import RecordingRunner  # noqa: E402
from nlsh.broker import PROTOCOL, Broker  # noqa: E402
from nlsh.desktop import SystemContext, build_registry  # noqa: E402
from run_actions import OllamaNativeClient  # noqa: E402
from tests.fixture_desktop import build  # noqa: E402

try:
    from nlsh import warmup  # noqa: E402
except ImportError:          # nlsh 0.1/0.2 (the "before" numbers): no warm-up yet
    warmup = None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--endpoint", default="http://localhost:11434")
    ap.add_argument("--model", default="qwen3:4b-instruct-2507-q4_K_M")
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--num-ctx", type=int, default=4096)
    ap.add_argument("--repeat", type=int, default=2)
    ap.add_argument("--keep-alive", default="10m")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    base = args.endpoint[:-3] if args.endpoint.rstrip("/").endswith("/v1") else args.endpoint.rstrip("/")

    ctx = SystemContext(environ=build(tempfile.mkdtemp(prefix="nlsh-probe-")), apps_ttl=1e9)
    registry = build_registry()
    cfg = config_mod.load(path=os.path.join(tempfile.mkdtemp(), "none.toml"), environ={},
                          system_path=os.devnull)
    cfg.endpoint, cfg.model, cfg.timeout = base + "/v1", args.model, 600.0
    cfg.keep_alive = args.keep_alive
    options = {"num_gpu": 0, "num_thread": args.threads, "num_ctx": args.num_ctx}
    native = OllamaNativeClient(base, args.model, options, 600.0)
    native.keep_alive = args.keep_alive
    broker = Broker(cfg, registry=registry, ctx=ctx, runner=RecordingRunner(), client_factory=lambda c: native)
    original = act.ACT_SYSTEM
    rows = []

    def nonce():
        act.ACT_SYSTEM = f"Session {uuid.uuid4()}\n" + original

    def do_act(label, text="wifi'yi kapat"):
        t = time.monotonic()
        resp = broker.handle({"v": PROTOCOL, "op": "act", "text": text})
        wall = time.monotonic() - t
        res = resp.get("result") or {}
        usage = res.get("usage") or {}
        row = {"what": label, "wall": round(wall, 2), "prompt_tokens": usage.get("prompt_tokens"),
               "prompt_seconds": usage.get("prompt_seconds"), "gen_tokens": usage.get("completion_tokens"),
               "gen_seconds": usage.get("completion_seconds"),
               "result": f"{res.get('action')} {json.dumps(res.get('params'), ensure_ascii=False)}"
                         if res.get("status") == "ok" else (res.get("message") or resp.get("error"))}
        rows.append(row)
        print(f"  {label:34} {wall:6.2f} sn  istem {row['prompt_tokens']} token / işleme {row['prompt_seconds']} sn"
              f"  üretim {row['gen_tokens']} token {row['gen_seconds']} sn -> {row['result']}", flush=True)
        return row

    print(f"model {args.model}, {args.threads} iş parçacığı, num_gpu=0, num_ctx={args.num_ctx}")
    do_act("yükleme / ısınma (ölçüme dahil değil)")
    for i in range(args.repeat):
        nonce()
        do_act(f"soğuk (önbellek yok) #{i + 1}")
    do_act("sıcak (aynı istem, önbellekte)")
    if warmup is not None:
        for i in range(args.repeat):
            nonce()
            w = warmup.Warmer(cfg, registry, ctx, client_factory=lambda c: native, log=lambda m: None)
            t = time.monotonic()
            outcome = w.warm_now("probe")
            ws = time.monotonic() - t
            rows.append({"what": f"ısıtma #{i + 1}", "wall": round(ws, 2), "result": outcome})
            print(f"  {'ısıtma (nlshd, arka planda) #' + str(i + 1):34} {ws:6.2f} sn -> {outcome}", flush=True)
            do_act(f"ısıtmadan sonraki ilk istek #{i + 1}")
        # A request that arrives while the warm-up is still running cancels it.
        nonce()
        w = warmup.Warmer(cfg, registry, ctx, client_factory=lambda c: native, log=lambda m: None)
        done = {}
        th = threading.Thread(target=lambda: done.setdefault("r", w.warm_now("probe")))
        th.start()
        time.sleep(8.0)
        w.request_started("act")
        row = do_act("ısıtma sürerken gelen istek (8 sn)")
        w.request_finished("act", True)
        th.join(60)
        row["warmup_outcome"] = done.get("r")
        print(f"  (yarıda kalan ısıtma: {done.get('r')})")
    act.ACT_SYSTEM = original
    # Leave the model as an ordinary client would (server default keep-alive).
    try:
        native.touch("5m")
    except Exception:
        pass
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"started": time.strftime("%Y-%m-%d %H:%M:%S"), "model": args.model, "threads": args.threads,
                       "num_ctx": args.num_ctx, "rows": rows}, fh, ensure_ascii=False, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
