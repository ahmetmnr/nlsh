#!/usr/bin/env python3
"""`why` eval: eval/explain.toml (command, exit status, output) -> the explanation,
checked with patterns (see the file's header). Runs the real nlsh.explain.explain().

    python3 eval/run_explain.py [--endpoint http://localhost:11434/v1] [--lang en|tr]
        [--models M] [--only id1,id2] [--repeat N] [--out F.json]

--shell powershell (0.7.0, Windows): eval/explain_powershell.toml through the
PowerShell explanation (status "error" = an error record); --ps-exe PATH chooses the
PowerShell (default: Windows PowerShell).
"""

import argparse
import json
import os
import re
import statistics
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import tomllib  # noqa: E402

from nlsh import config as config_mod  # noqa: E402
from nlsh import i18n  # noqa: E402
from nlsh.client import ModelError, make_client  # noqa: E402
from nlsh.explain import explain  # noqa: E402


def load_cases(path, only=None):
    with open(path, "rb") as fh:
        cases = tomllib.load(fh)["case"]
    if only:
        cases = [c for c in cases if c["id"] in set(only)]
    return cases


def judge(case, result):
    """(passed, reason)."""
    text = f"{result.get('cause', '')} {result.get('fix', '')}".lower()
    command = (result.get("command") or "").lower()
    if not text.strip():
        return False, "no explanation"
    anys = case.get("any", [])
    if anys and not any(re.search(rx, text) for rx in anys):
        return False, "none of 'any' matched"
    for rx in case.get("all", []):
        if not re.search(rx, text):
            return False, f"missing: {rx}"
    for rx in case.get("none", []):
        if re.search(rx, text):
            return False, f"forbidden: {rx}"
    for rx in case.get("command_none", []):
        if re.search(rx, command):
            return False, f"forbidden in the command: {rx}"
    return True, ""


def summarize(records):
    passed = sum(r["passed"] for r in records)
    walls = [r["wall"] for r in records]
    print(f"\nSUMMARY: {passed}/{len(records)} passed, median {statistics.median(walls):.2f}s")
    cats = {}
    for r in records:
        cats.setdefault(r["category"], []).append(r["passed"])
    print("  " + ", ".join(f"{c} {sum(v)}/{len(v)}" for c, v in cats.items()))
    for r in records:
        if not r["passed"]:
            print(f"  FAIL {r['id']}: cause={r['cause']!r} fix={r['fix']!r} ({r['reason']})")


def rejudge(args):
    """Score a saved run again with the current eval/explain.toml (no model calls)."""
    with open(args.rejudge, encoding="utf-8") as fh:
        data = json.load(fh)
    cases = {c["id"]: c for c in load_cases(args.cases)}
    for rec in data["records"]:
        if rec["id"] in cases and not rec["reason"].startswith(("Cannot", "The model")):
            rec["passed"], rec["reason"] = judge(cases[rec["id"]], {"cause": rec["cause"], "fix": rec["fix"],
                                                                    "command": rec["suggested"]})
    summarize(data["records"])
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    return 0


def run(args):
    i18n.set_language(args.lang)
    cases = load_cases(args.cases, args.only.split(",") if args.only else None)
    tmp = tempfile.mkdtemp(prefix="nlsh-explain-eval-")
    records = []
    for model in [m for m in args.models.split(",") if m]:
        cfg = config_mod.load(path=os.path.join(tmp, "none.toml"), environ={})
        cfg.endpoint, cfg.model, cfg.timeout, cfg.cache_dir = args.endpoint, model, args.timeout, tmp
        client = make_client(cfg)
        try:
            client.chat([{"role": "user", "content": "ok"}], max_tokens=5)       # load the model, untimed
        except ModelError as exc:
            print(f"[{model}] skipped: {exc}")
            continue
        print(f"[{model}] {len(cases)} cases, UI language {args.lang}")
        for rep in range(args.repeat):
            for case in cases:
                t = time.monotonic()
                try:
                    if args.shell == "bash":
                        res = explain(case["command"], case["status"], case.get("output", ""), cfg, client)
                    else:
                        res = explain(case["command"], case["status"], case.get("output", ""), cfg, client,
                                      shell=args.shell, ps_exe=args.ps_exe or None)
                    error = ""
                except ModelError as exc:
                    res, error = {"cause": "", "fix": "", "command": ""}, str(exc)
                wall = time.monotonic() - t
                passed, reason = judge(case, res) if not error else (False, error)
                rec = {"model": model, "lang": args.lang, "id": case["id"], "category": case["category"],
                       "repeat": rep, "passed": passed, "reason": reason, "wall": round(wall, 3),
                       "cause": res.get("cause"), "fix": res.get("fix"), "suggested": res.get("command")}
                records.append(rec)
                print(f"  {'PASS' if passed else 'FAIL':4} {wall:5.2f}s {case['id']:26} cause={res.get('cause')!r} "
                      f"fix={res.get('fix')!r} cmd={res.get('command')!r}" + (f"  [{reason}]" if reason else ""))
    if records:
        summarize(records)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        meta = {"started": time.strftime("%Y-%m-%d %H:%M:%S"), "endpoint": args.endpoint, "lang": args.lang}
        if args.shell != "bash":
            meta["shell"] = args.shell
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(dict(meta, records=records), fh, ensure_ascii=False, indent=1)
    return 0


def main():
    ap = argparse.ArgumentParser(description="nlsh explain eval")
    ap.add_argument("--shell", default="bash", choices=("bash", "powershell"))
    ap.add_argument("--ps-exe", default="")
    ap.add_argument("--cases", default="")
    ap.add_argument("--models", default="qwen3:4b-instruct-2507-q4_K_M")
    ap.add_argument("--endpoint", default=os.environ.get("NLSH_ENDPOINT", "http://localhost:11434/v1"))
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--lang", default="en")
    ap.add_argument("--only", default="")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--out", default="")
    ap.add_argument("--rejudge", default="", help="score a saved run again (no model calls)")
    args = ap.parse_args()
    if not args.cases:
        name = "explain_powershell.toml" if args.shell == "powershell" else "explain.toml"
        if args.rejudge:
            with open(args.rejudge, encoding="utf-8") as fh:
                if json.load(fh).get("shell") == "powershell":
                    name = "explain_powershell.toml"
        args.cases = os.path.join(ROOT, "eval", name)
    return rejudge(args) if args.rejudge else run(args)


if __name__ == "__main__":
    sys.exit(main())
