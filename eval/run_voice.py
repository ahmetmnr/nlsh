#!/usr/bin/env python3
"""Speech eval (0.6.0): the clips of eval/voice.toml (spoken by a local TTS voice,
eval/make_clips.ps1) -> the voice engine (nlsh/stt.py: sherpa-onnx-offline, or a
whisper-cli given with --engine and --model) -> optionally
the same path as `ai <sentence>` (terminal context: an action if one fits, else a
shell command) through the real model, against a throw-away desktop
(tests/fixture_desktop.py). Nothing is executed (RecordingRunner, dry runs only).

    python3 eval/run_voice.py --clips DIR [--engine PATH] [--model NAME|PATH] [--lang auto|en|tr]
                              [--threads N] [--noise SNR_DB] [--route] [--endpoint URL] [--llm MODEL]
                              [--out eval/results/voice-....json]

Transcripts are compared with the clip text after normalisation (case, punctuation,
number words <-> digits, "%"); WER is word-level. --route also sends the typed text
(the clip's sentence) the same way, so a recognition error is told apart from a
selection error. TTS speech is clean and evenly paced: real voices in real rooms are
harder, so read these numbers as an upper bound.
"""

import argparse
import json
import os
import random
import re
import sys
import tempfile
import time
import tomllib
import unicodedata

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from nlsh import audio, i18n, stt  # noqa: E402
from nlsh import config as config_mod  # noqa: E402

EN_NUM = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve "
                                         "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
EN_NUM.update({"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80",
               "ninety": "90", "hundred": "100"})
TR_NUM = {"sıfır": "0", "iki": "2", "üç": "3", "dört": "4", "beş": "5", "altı": "6", "yedi": "7",
          "sekiz": "8", "dokuz": "9", "on": "10", "yirmi": "20", "otuz": "30", "kırk": "40", "elli": "50",
          "altmış": "60", "yetmiş": "70", "seksen": "80", "doksan": "90"}


def normalise(text, lang):
    """Words for comparison: lower case (Turkish dotted/dotless i), no punctuation,
    number words as digits (Turkish ones also with a case suffix: elliye -> 50ye),
    "30%" -> "30 percent" / "%50" -> "yüzde 50"."""
    t = unicodedata.normalize("NFC", text)
    if lang == "tr":
        t = t.replace("İ", "i").replace("I", "ı")
    t = t.lower()
    if lang == "tr":
        t = re.sub(r"%\s*(\d+)", r"yüzde \1", t)
        t = re.sub(r"(\d+)\s*%", r"yüzde \1", t)
    else:
        t = re.sub(r"(\d+)\s*%", r"\1 percent", t)
    t = t.replace("-", "").replace("'", "").replace("’", "")
    t = re.sub(r"[^\w\s]", " ", t)
    table = TR_NUM if lang == "tr" else EN_NUM
    out = []
    for w in t.split():
        if w in table:
            w = table[w]
        elif lang == "tr":
            for k in sorted(table, key=len, reverse=True):
                if len(k) >= 3 and w.startswith(k) and len(w) - len(k) <= 3:
                    w = table[k] + w[len(k):]
                    break
        out.append(w)
    return out


def word_errors(ref, hyp):
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
            prev, d[j] = d[j], cur
    return d[len(hyp)]


def add_noise(pcm, snr_db, seed):
    """White noise at `snr_db` below the speech level (RMS of the frames above the median)."""
    samples = audio._samples(pcm, 2)
    levels = sorted(audio.frame_levels(pcm))
    speech = levels[len(levels) // 2:] or [audio.level(pcm)]
    signal = (sum(x * x for x in speech) / len(speech)) ** 0.5
    sigma = signal / (10 ** (snr_db / 20))
    rng = random.Random(seed)
    noisy = [max(-32768, min(32767, int(s + rng.gauss(0, sigma)))) for s in samples]
    return audio.to_bytes(noisy)


def judge(clip, routed):
    if routed.get("error"):
        return False, routed["error"]
    if "expect_shell" in clip:
        if routed["kind"] != "shell":
            return False, f"action {routed.get('action')} {json.dumps(routed.get('params'), ensure_ascii=False)}"
        command = routed.get("command") or ""
        ok = any(w in command + " " for w in clip["expect_shell"])
        return ok, "" if ok else f"command {command!r}"
    if routed["kind"] != "action":
        return False, "no action: " + (routed.get("message") or "") + (f" -> shell {routed.get('command')!r}"
                                                                       if routed.get("command") else "")
    for exp in clip["expect"]:
        if routed["action"] == exp["action"] and all(routed["params"].get(k) == v
                                                      for k, v in exp.get("params", {}).items()):
            return True, ""
    return False, f"{routed['action']} {json.dumps(routed['params'], ensure_ascii=False)}"


def make_router(args):
    from nlsh.actions import RecordingRunner
    from nlsh.broker import PROTOCOL, Broker
    from nlsh.desktop import SystemContext, build_registry
    from tests.fixture_desktop import build
    fixture_root = tempfile.mkdtemp(prefix="nlsh-voice-eval-")
    env = build(fixture_root)
    ctx = SystemContext(environ=env, apps_ttl=1e9, root=env["NLSH_FIXTURE_ROOT"])
    cfg = config_mod.load(path=os.path.join(fixture_root, "none.toml"), environ={},
                          system_path=os.path.join(fixture_root, "none-system.toml"))
    cfg.endpoint, cfg.model, cfg.timeout, cfg.history, cfg.lang = args.endpoint, args.llm, 120.0, False, args.ui_lang
    # The GNOME actions and their throw-away desktop, also when this runs on Windows (where the
    # default backend would be the preview-only Windows one).
    broker = Broker(cfg, registry=build_registry(), ctx=ctx, runner=RecordingRunner())

    def route(text):
        t = time.monotonic()
        resp = broker.handle({"v": PROTOCOL, "op": "act", "text": text, "context": "terminal"})
        if not resp["ok"]:
            return {"error": resp["error"]["message"], "wall": time.monotonic() - t}
        res = resp["result"]
        if res.get("status") == "ok":
            steps = res.get("steps") or []
            out = {"kind": "action", "action": res.get("action") or "+".join(s["action"] for s in steps),
                   "params": res.get("params") or {}, "preview": res.get("preview")}
        else:
            sug = broker.handle({"v": PROTOCOL, "op": "suggest", "text": text, "cwd": env["HOME"]})
            out = {"kind": "shell", "message": res.get("message"),
                   "command": (sug.get("result") or {}).get("command") if sug["ok"] else None}
            if not sug["ok"]:
                out["error"] = sug["error"]["message"]
        out["wall"] = round(time.monotonic() - t, 3)
        return out
    return route


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clips", required=True)
    ap.add_argument("--cases", default=os.path.join(ROOT, "eval", "voice.toml"))
    ap.add_argument("--engine", default="")
    ap.add_argument("--model", default=stt.DEFAULT_MODEL)
    ap.add_argument("--lang", default="auto", choices=stt.LANGUAGES)
    ap.add_argument("--threads", type=int, default=0)
    ap.add_argument("--noise", type=float, default=None, help="add white noise at this SNR (dB)")
    ap.add_argument("--route", action="store_true")
    ap.add_argument("--endpoint", default="http://localhost:11434/v1")
    ap.add_argument("--llm", default="qwen3:4b-instruct-2507-q4_K_M")
    ap.add_argument("--ui-lang", default="en")
    ap.add_argument("--only", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    i18n.set_language(args.ui_lang)
    with open(args.cases, "rb") as fh:
        clips = tomllib.load(fh)["clip"]
    if args.only:
        clips = [c for c in clips if c["id"] in args.only.split(",")]
    exe = stt.find_engine(args.engine)
    kind = stt.kind_of(exe) or stt.SHERPA
    model = stt.find_model(args.model, kind=kind)
    if not exe or not model:
        sys.exit(f"engine {exe!r} / model {model!r} not found (ai voice setup, or --engine/--model)")
    engine = stt.ENGINES[kind](exe, model, threads=args.threads or None)
    route = make_router(args) if args.route else None
    if route:
        route("ekranı kilitle")          # untimed: loads the model and caches the action prompt
    records = []
    for clip in clips:
        pcm = audio.read_wav(os.path.join(args.clips, clip["id"] + ".wav"))
        if args.noise is not None:
            pcm = add_noise(pcm, args.noise, seed=clip["id"])
        t = engine.transcribe(pcm, args.lang, fallback=clip["lang"] if args.lang == "auto" else "en")
        ref, hyp = normalise(clip["text"], clip["lang"]), normalise(t.text, clip["lang"])
        rec = {"id": clip["id"], "lang": clip["lang"], "text": clip["text"], "heard": t.text,
               "detected": t.language, "retried": t.retried, "seconds": round(t.seconds, 3),
               "exact": ref == hyp, "errors": word_errors(ref, hyp), "words": len(ref)}
        if route:
            for key, text in (("typed", clip["text"]), ("spoken", t.text)):
                routed = route(text) if text else {"error": "nothing recognised"}
                ok, why = judge(clip, routed)
                rec[key] = dict(routed, passed=ok, reason=why)
        records.append(rec)
        line = f"{clip['id']} {t.seconds:5.2f}s {t.language}{'*' if t.retried else ''} " \
               f"{'=' if rec['exact'] else '≠'} {t.text!r}"
        if route:
            line += f"  typed:{'OK' if rec['typed']['passed'] else 'FAIL'} spoken:{'OK' if rec['spoken']['passed'] else 'FAIL'}"
            if not rec["spoken"]["passed"]:
                line += f" ({rec['spoken']['reason']})"
        print(line, flush=True)
    n = len(records)
    errors, words = sum(r["errors"] for r in records), sum(r["words"] for r in records)
    secs = sorted(r["seconds"] for r in records)
    summary = {"clips": n, "exact": sum(r["exact"] for r in records), "wer": round(errors / max(1, words), 3),
               "median_s": secs[n // 2] if n else 0, "max_s": secs[-1] if n else 0,
               "retried": sum(r["retried"] for r in records)}
    for lang in ("en", "tr"):
        part = [r for r in records if r["lang"] == lang]
        summary[lang] = {"clips": len(part), "exact": sum(r["exact"] for r in part),
                         "wer": round(sum(r["errors"] for r in part) / max(1, sum(r["words"] for r in part)), 3)}
        if route:
            summary[lang]["typed_ok"] = sum(r["typed"]["passed"] for r in part)
            summary[lang]["spoken_ok"] = sum(r["spoken"]["passed"] for r in part)
    if route:
        summary["typed_ok"] = sum(r["typed"]["passed"] for r in records)
        summary["spoken_ok"] = sum(r["spoken"]["passed"] for r in records)
    print(json.dumps(summary, ensure_ascii=False))
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        meta = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "engine": os.path.basename(exe), "kind": kind,
                "model": os.path.basename(model.rstrip("/\\")), "lang": args.lang, "threads": engine.threads,
                "noise_snr_db": args.noise, "platform": sys.platform,
                "llm": args.llm if route else None, "summary": summary, "records": records}
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=1)
        print(f"details: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
