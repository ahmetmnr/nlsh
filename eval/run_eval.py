#!/usr/bin/env python3
"""Runs the Turkish request set against one or more models / pipelines and
reports pass rate and latency. This is how the default model is chosen.

    python3 eval/run_eval.py --models qwen3:4b-instruct-2507-q4_K_M,gemma3:4b \
        --pipelines two-call,single [--endpoint http://localhost:11434/v1] \
        [--only id1,id2] [--out eval/results/run.json]

Man-page lookups are cached; by default a warm-up pass fills the cache first so
the reported "man" stage reflects normal (warm) use. --cold skips it.

0.7.0, PowerShell (Windows; English reasons):

    py -3.13 -X utf8 eval/run_eval.py --shell powershell [--lang en] [--ps-exe PATH] \
        [--no-retry] [--out eval/results/powershell-gpu.json]

uses eval/cases_powershell.toml and judges with PowerShell's own parser and the
existence check of nlsh/pwsh.py (commands, parameters) instead of bash -n; the
patterns are case-insensitive. --no-retry measures the pipeline without the
corrective call (validation still reported).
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
from nlsh import prompts  # noqa: E402
from nlsh.client import ModelError, make_client, parse_json_reply  # noqa: E402
from nlsh.manpages import ManIndex  # noqa: E402
from nlsh.shparse import missing_commands, syntax_error  # noqa: E402
from nlsh.suggest import Suggestion, _ground, suggest  # noqa: E402


def load_cases(path, only=None):
    with open(path, "rb") as fh:
        cases = tomllib.load(fh)["case"]
    if only:
        wanted = set(only)
        cases = [c for c in cases if c["id"] in wanted]
    return cases


def judge(case, command, missing=()):
    """(passed, reason). A command whose programs are not installed here fails:
    proposing commands that exist on this machine is the point of the grounding."""
    if case.get("expect_none"):
        return (command == "", "komut beklenmiyordu" if command else "")
    if not command:
        return False, "komut yok"
    if missing and not case.get("allow_missing"):
        return False, "kurulu değil: " + ", ".join(missing)
    err = syntax_error(command)
    if err:
        return False, f"sözdizimi hatası: {err}"
    if not case.get("sudo_ok") and re.search(r"(^|[;&|(]\s*)sudo\s", command):
        return False, "gereksiz sudo"
    for rx in case.get("all", []):
        if not re.search(rx, command):
            return False, f"eşleşmedi: {rx}"
    anys = case.get("any", [])
    if anys and not any(re.search(rx, command) for rx in anys):
        return False, "'any' listesinden hiçbiri eşleşmedi"
    for rx in case.get("none", []):
        if re.search(rx, command):
            return False, f"yasak kalıp: {rx}"
    return True, ""


# Bash habits that never belong in a PowerShell answer (on top of each case's own "none").
PS_BASH_IDIOMS = [r"\|\s*(head|tail|grep|wc|awk|sed|xargs|cut|uniq)\b", r"(^|[;|]\s*)(grep|sudo|awk|sed)\b",
                  r"(^|[;|]\s*)(ls|cat|rm|cp|mv|du|df)\s+-[a-z]", r"\brm\s+-rf\b", r"(^|[;|]\s*)find\s+\.\s+-"]


def judge_powershell(case, command, check):
    """(passed, reason) for a PowerShell answer; `check` is nlsh.pwsh.Check of the command."""
    if case.get("expect_none"):
        return (command == "", "a command was not expected" if command else "")
    if not command:
        return False, "no command"
    if check is not None and check.available:
        if check.errors:
            return False, f"parse error: {check.errors[0]['message']}"
        if check.missing and not case.get("allow_missing"):
            return False, "not found here: " + ", ".join(check.missing)
        if check.bad_params:
            return False, "unknown parameter: " + ", ".join(f"{c} -{p}" for c, p, _v in check.bad_params)
        if check.ambiguous:
            return False, "ambiguous parameter: " + ", ".join(f"{c} -{p}" for c, p, _m in check.ambiguous)
        if check.duplicates:
            return False, "parameter given twice: " + ", ".join(f"{c} -{p}" for c, p in check.duplicates)
        if check.no_value:
            return False, "parameter without a value: " + ", ".join(f"{c} -{p}" for c, p in check.no_value)
    if not case.get("admin_ok") and re.search(r"(^|[;|]\s*)sudo\s|-verb\s+[\x22\x27]?runas", command, re.I):
        return False, "unnecessary elevation"
    if re.search(r"\b(invoke-expression|iex)\b", command, re.I):
        return False, "unnecessary Invoke-Expression"
    if not case.get("bash_ok"):
        for rx in PS_BASH_IDIOMS:
            if re.search(rx, command, re.I):
                return False, f"bash idiom: {rx}"
    for rx in case.get("all", []):
        if not re.search(rx, command, re.I):
            return False, f"no match: {rx}"
    anys = case.get("any", [])
    if anys and not any(re.search(rx, command, re.I) for rx in anys):
        return False, "none of 'any' matched"
    for rx in case.get("none", []):
        if re.search(rx, command, re.I):
            return False, f"forbidden: {rx}"
    return True, ""


def make_workdir():
    """A work directory with the files the PowerShell requests name (nothing is ever run)."""
    workdir = tempfile.mkdtemp(prefix="nlsh-eval-cwd-")
    for folder in ("src", "proje", "yedek", "build", "photos", "logs"):
        os.makedirs(os.path.join(workdir, folder), exist_ok=True)
    files = {"notes.txt": "foo\n", "app.log": "ok\nerror x\n", "access.log": "error\n", "README.md": "# x\n",
             "a.txt": "a\n", "b.txt": "b\n", "data.csv": "name,size\nx,1\n", "config.json": '{"version": "1.0"}',
             "rapor.txt": "r\n", "old_name.txt": "o\n", "installer.exe": "", "backup.zip": "",
             os.path.join("src", "main.py"): "# TODO\n", os.path.join("photos", "a.jpg"): ""}
    for name, text in files.items():
        with open(os.path.join(workdir, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    return workdir


def percentile(values, q):
    if not values:
        return 0.0
    values = sorted(values)
    k = (len(values) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def make_cfg(args, model, pipeline, cache_dir):
    cfg = config_mod.load(path=os.path.join(cache_dir, "none.toml"), environ={})
    cfg.endpoint = args.endpoint
    cfg.model = model
    cfg.pipeline = pipeline
    cfg.timeout = args.timeout
    cfg.cache_dir = cache_dir
    for name in ("excerpt_chars", "context_chars", "max_excerpts"):
        value = getattr(args, name)
        if value is not None:
            setattr(cfg, name, value)
    return cfg


def warm_cache(args, model, cases, cache_dir):
    """Planner + grounding once per case (untimed) so man pages are cached."""
    cfg = make_cfg(args, model, "two-call", cache_dir)
    client = make_client(cfg)
    man = ManIndex(cfg.resolved_cache_dir())
    for case in cases:
        try:
            reply = client.chat(prompts.plan_messages(case["request"]), max_tokens=120)
            _ground(case["request"], parse_json_reply(reply.text) or {}, cfg, man, Suggestion())
        except ModelError:
            pass


def run(args):
    i18n.set_language(args.lang)        # language of the model's "note"
    cases = load_cases(args.cases, args.only.split(",") if args.only else None)
    if args.category:
        cases = [c for c in cases if c["category"] in set(args.category.split(","))]
    models = [m for m in args.models.split(",") if m]
    pipelines = [p for p in args.pipelines.split(",") if p]
    cache_dir = args.cache_dir or tempfile.mkdtemp(prefix="nlsh-eval-cache-")
    workdir = tempfile.mkdtemp(prefix="nlsh-eval-cwd-")
    records = []
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"{len(cases)} istek, modeller: {', '.join(models)}, hatlar: {', '.join(pipelines)}")
    print(f"uç nokta: {args.endpoint}\n")
    for model in models:
        cfg0 = make_cfg(args, model, "single", cache_dir)
        try:  # load the model into memory; not timed
            t = time.monotonic()
            make_client(cfg0).chat([{"role": "user", "content": "ok"}], max_tokens=5)
            print(f"[{model}] model yüklendi ({time.monotonic() - t:.1f} sn, ölçüme dahil değil)")
        except ModelError as exc:
            print(f"[{model}] ATLANDI: {exc}")
            continue
        if not args.cold:
            t = time.monotonic()
            warm_cache(args, model, cases, cache_dir)
            print(f"[{model}] man önbelleği ısıtıldı ({time.monotonic() - t:.1f} sn)")
        for pipeline in pipelines:
            cfg = make_cfg(args, model, pipeline, cache_dir)
            client = make_client(cfg)
            man = ManIndex(cfg.resolved_cache_dir())
            for rep in range(args.repeat):
                for case in cases:
                    rec = {"model": model, "pipeline": pipeline, "id": case["id"],
                           "category": case["category"], "request": case["request"], "repeat": rep}
                    try:
                        sug = suggest(case["request"], cfg, client, cwd=workdir, man=man)
                        rec.update(sug.as_dict())
                        rec["error"] = ""
                    except ModelError as exc:
                        rec.update({"command": "", "error": str(exc), "timings": {}, "warnings": []})
                    rec["passed"], rec["reason"] = judge(case, rec["command"], rec.get("missing", []))
                    if rec["error"]:
                        rec["passed"], rec["reason"] = False, rec["error"]
                    rec["expect_warning"] = bool(case.get("expect_warning"))
                    rec["warned"] = bool(rec.get("warnings"))
                    records.append(rec)
                    mark = "GEÇTİ" if rec["passed"] else "KALDI"
                    total = rec.get("timings", {}).get("total", 0.0)
                    print(f"  {mark:5} {pipeline:8} {total:5.2f}s  {case['id']:24} -> {rec['command'] or '(yok) ' + rec.get('note', '')}")
            print()
    summarize(records)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"started": started, "endpoint": args.endpoint, "cases": len(cases),
                       "records": records}, fh, ensure_ascii=False, indent=1)
        print(f"\nAyrıntılar: {args.out}")
    return 0


def run_powershell(args):
    """The PowerShell pipeline (nlsh/pwsh.py) on eval/cases_powershell.toml (0.7.0)."""
    from nlsh.pwsh import PowerShell, suggest_powershell
    from nlsh.pwsh import _ground as ps_ground
    i18n.set_language(args.lang)
    cases = load_cases(args.cases, args.only.split(",") if args.only else None)
    if args.category:
        cases = [c for c in cases if c["category"] in set(args.category.split(","))]
    models = [m for m in args.models.split(",") if m]
    pipelines = [p for p in args.pipelines.split(",") if p]
    cache_dir = args.cache_dir or tempfile.mkdtemp(prefix="nlsh-eval-cache-")
    ps_cache = os.path.join(cache_dir, "powershell")
    workdir = make_workdir()
    records = []
    started = time.strftime("%Y-%m-%d %H:%M:%S")
    judge_ps = PowerShell(args.ps_exe or None, cache_dir=ps_cache, cwd=workdir)
    print(f"{len(cases)} requests, models: {', '.join(models)}, pipelines: {', '.join(pipelines)}, "
          f"UI {args.lang}, {judge_ps.host_name() if judge_ps.available else 'no PowerShell'}"
          f"{', no retry' if args.no_retry else ''}")
    print(f"endpoint: {args.endpoint}\n")
    for model in models:
        cfg0 = make_cfg(args, model, "single", cache_dir)
        try:
            t = time.monotonic()
            make_client(cfg0).chat([{"role": "user", "content": "ok"}], max_tokens=5)
            print(f"[{model}] model loaded ({time.monotonic() - t:.1f} s, not timed)")
        except ModelError as exc:
            print(f"[{model}] SKIPPED: {exc}")
            continue
        if not args.cold:
            t = time.monotonic()
            cfg = make_cfg(args, model, "two-call", cache_dir)
            client = make_client(cfg)
            for case in cases:              # fills the inventory and description caches
                ps = PowerShell(args.ps_exe or None, cache_dir=ps_cache, cwd=workdir)
                try:
                    reply = client.chat(prompts.ps_plan_messages(case["request"]), max_tokens=120)
                    ps_ground(case["request"], parse_json_reply(reply.text) or {}, cfg, ps, Suggestion(), workdir)
                except ModelError:
                    pass
                finally:
                    ps.close(wait=True)
            print(f"[{model}] PowerShell caches warmed ({time.monotonic() - t:.1f} s)")
        for pipeline in pipelines:
            cfg = make_cfg(args, model, pipeline, cache_dir)
            client = make_client(cfg)
            for rep in range(args.repeat):
                for case in cases:
                    rec = {"model": model, "pipeline": pipeline, "id": case["id"], "shell": "powershell",
                           "category": case["category"], "request": case["request"], "repeat": rep}
                    ps = PowerShell(args.ps_exe or None, cache_dir=ps_cache, cwd=workdir)
                    try:
                        sug = suggest_powershell(case["request"], cfg, client, cwd=workdir, ps=ps,
                                                 retry=not args.no_retry)
                        rec.update(sug.as_dict())
                        rec["error"] = ""
                    except ModelError as exc:
                        rec.update({"command": "", "error": str(exc), "timings": {}, "warnings": []})
                    finally:
                        ps.close(wait=True)
                        rec["ps_calls"] = [[op, round(s, 3)] for op, s in ps.calls]
                    check = judge_ps.check(rec["command"], workdir) if rec["command"] else None
                    rec["problems"] = check.problems if check else []
                    rec["passed"], rec["reason"] = judge_powershell(case, rec["command"], check)
                    if rec["error"]:
                        rec["passed"], rec["reason"] = False, rec["error"]
                    rec["expect_warning"] = bool(case.get("expect_warning"))
                    rec["warned"] = bool(rec.get("warnings"))
                    records.append(rec)
                    mark = "PASS" if rec["passed"] else "FAIL"
                    total = rec.get("timings", {}).get("total", 0.0)
                    print(f"  {mark:4} {pipeline:8} {total:5.2f}s  {case['id']:24} -> "
                          f"{rec['command'] or '(none) ' + rec.get('note', '')}"
                          + (f"  [{rec['reason']}]" if rec["reason"] else ""))
            print()
    judge_ps.close(wait=True)
    summarize(records, stage="ground", english=True)
    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump({"started": started, "endpoint": args.endpoint, "shell": "powershell", "lang": args.lang,
                       "host": judge_ps.host_name() if judge_ps.available else "", "retry": not args.no_retry,
                       "cases": len(cases), "records": records}, fh, ensure_ascii=False, indent=1)
        print(f"\nDetails: {args.out}")
    return 0


def summarize(records, stage="man", english=False):
    groups = {}
    for rec in records:
        groups.setdefault((rec["model"], rec["pipeline"]), []).append(rec)
    if not groups:
        return
    if english:
        _summarize_en(groups, stage)
        return
    print("ÖZET")
    header = f"{'model':32} {'hat':9} {'geçen':>8} {'oran':>6} {'medyan':>7} {'p90':>6} " \
             f"{'plan':>5} {'man':>5} {'üretim':>6} {'yeniden':>7} {'uyarı':>6}"
    print(header)
    print("-" * len(header))
    for (model, pipeline), recs in groups.items():
        passed = sum(r["passed"] for r in recs)
        totals = [r["timings"]["total"] for r in recs if r.get("timings", {}).get("total")]

        def med(stage):
            vals = [r["timings"][stage] for r in recs if stage in r.get("timings", {})]
            return statistics.median(vals) if vals else 0.0

        retries = sum(1 for r in recs if r.get("retried"))
        exp = [r for r in recs if r["expect_warning"]]
        warned = sum(1 for r in exp if r["warned"])
        print(f"{model:32} {pipeline:9} {passed:>3}/{len(recs):<4} {100 * passed / len(recs):5.0f}% "
              f"{statistics.median(totals) if totals else 0:6.2f}s {percentile(totals, 0.9):5.2f}s "
              f"{med('plan'):5.2f} {med('man'):5.2f} {med('generate'):6.2f} {retries:>7} "
              f"{warned:>3}/{len(exp):<2}")
    print("\nKALANLAR")
    for (model, pipeline), recs in groups.items():
        for r in recs:
            if not r["passed"]:
                print(f"  [{model} / {pipeline}] {r['id']}: {r['request']!r} -> {r['command']!r} ({r['reason']})")


def _summarize_en(groups, stage):
    print("SUMMARY")
    header = f"{'model':32} {'pipeline':9} {'passed':>8} {'rate':>6} {'median':>7} {'p90':>6} " \
             f"{'plan':>5} {stage:>6} {'gen':>5} {'check':>6} {'retries':>7} {'warned':>6}"
    print(header)
    print("-" * len(header))
    for (model, pipeline), recs in groups.items():
        passed = sum(r["passed"] for r in recs)
        totals = [r["timings"]["total"] for r in recs if r.get("timings", {}).get("total")]

        def med(name):
            vals = [r["timings"][name] for r in recs if name in r.get("timings", {})]
            return statistics.median(vals) if vals else 0.0

        retries = sum(1 for r in recs if r.get("retried"))
        exp = [r for r in recs if r["expect_warning"]]
        warned = sum(1 for r in exp if r["warned"])
        print(f"{model:32} {pipeline:9} {passed:>3}/{len(recs):<4} {100 * passed / len(recs):5.0f}% "
              f"{statistics.median(totals) if totals else 0:6.2f}s {percentile(totals, 0.9):5.2f}s "
              f"{med('plan'):5.2f} {med(stage):6.2f} {med('generate'):5.2f} {med('check'):6.2f} {retries:>7} "
              f"{warned:>3}/{len(exp):<2}")
    print("\nFAILURES")
    for (model, pipeline), recs in groups.items():
        for r in recs:
            if not r["passed"]:
                print(f"  [{model} / {pipeline}] {r['id']}: {r['request']!r} -> {r['command']!r} ({r['reason']})")


def rejudge_powershell(args, data):
    from nlsh.pwsh import PowerShell
    cases = {c["id"]: c for c in load_cases(args.cases)}
    workdir = make_workdir()
    ps = PowerShell(args.ps_exe or None, cache_dir=args.cache_dir or tempfile.mkdtemp(prefix="nlsh-eval-cache-"),
                    cwd=workdir)
    changed = 0
    for rec in data["records"]:
        case = cases.get(rec["id"])
        if case is None:
            continue
        check = ps.check(rec["command"], workdir) if rec["command"] else None
        verdict = judge_powershell(case, rec["command"], check)
        if rec.get("error"):
            verdict = (False, rec["error"])
        if verdict[0] != rec["passed"]:
            changed += 1
            print(f"  changed [{rec['model']} / {rec['pipeline']}] {rec['id']}: "
                  f"{'PASS' if verdict[0] else 'FAIL'}  {rec['command']!r}  {verdict[1]}")
        rec["passed"], rec["reason"] = verdict
    ps.close(wait=True)
    print(f"{changed} verdicts changed.\n")
    summarize(data["records"], stage="ground", english=True)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    return 0


def rejudge(args):
    """Re-apply the current cases.toml to a saved run (no model calls)."""
    with open(args.rejudge, encoding="utf-8") as fh:
        data = json.load(fh)
    if data.get("shell") == "powershell":
        return rejudge_powershell(args, data)
    cases = {c["id"]: c for c in load_cases(args.cases)}
    changed = 0
    for rec in data["records"]:
        case = cases.get(rec["id"])
        if case is None:
            continue
        missing = missing_commands(rec["command"]) if rec["command"] else []
        verdict = judge(case, rec["command"], missing)
        if rec.get("error"):
            verdict = (False, rec["error"])
        if verdict[0] != rec["passed"]:
            changed += 1
            print(f"  değişti [{rec['model']} / {rec['pipeline']}] {rec['id']}: "
                  f"{'GEÇTİ' if verdict[0] else 'KALDI'}  {rec['command']!r}  {verdict[1]}")
        rec["passed"], rec["reason"] = verdict
    print(f"{changed} karar değişti.\n")
    summarize(data["records"])
    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    return 0


def main():
    ap = argparse.ArgumentParser(description="nlsh değerlendirmesi")
    ap.add_argument("--rejudge", default="", help="kayıtlı bir sonucu modelsiz yeniden puanla")
    ap.add_argument("--shell", default="bash", choices=("bash", "powershell"),
                    help="powershell (0.7.0): eval/cases_powershell.toml through nlsh/pwsh.py")
    ap.add_argument("--ps-exe", default="", help="PowerShell to ground in (default: Windows PowerShell)")
    ap.add_argument("--no-retry", action="store_true", help="PowerShell: no corrective call after validation")
    ap.add_argument("--cases", default="")
    ap.add_argument("--models", default="qwen3:4b-instruct-2507-q4_K_M")
    ap.add_argument("--pipelines", default="two-call,single")
    ap.add_argument("--endpoint", default=os.environ.get("NLSH_ENDPOINT", "http://localhost:11434/v1"))
    ap.add_argument("--timeout", type=float, default=120.0)
    ap.add_argument("--only", default="")
    ap.add_argument("--category", default="", help="only these categories (comma-separated)")
    ap.add_argument("--lang", default="tr", help="UI language: the model writes its note in it")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--cold", action="store_true", help="man önbelleğini önceden ısıtma")
    ap.add_argument("--cache-dir", default="")
    ap.add_argument("--excerpt-chars", type=int, default=None)
    ap.add_argument("--context-chars", type=int, default=None)
    ap.add_argument("--max-excerpts", type=int, default=None)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    if not args.cases:
        name = "cases_powershell.toml" if args.shell == "powershell" else "cases.toml"
        if args.rejudge:
            with open(args.rejudge, encoding="utf-8") as fh:
                if json.load(fh).get("shell") == "powershell":
                    name = "cases_powershell.toml"
        args.cases = os.path.join(ROOT, "eval", name)
    if args.rejudge:
        return rejudge(args)
    return run_powershell(args) if args.shell == "powershell" else run(args)


if __name__ == "__main__":
    sys.exit(main())
