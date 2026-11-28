"""Request handling shared by nlshd and the in-process fallback.

Broker.handle(request dict) -> response dict, never raises (except
KeyboardInterrupt). The daemon feeds it lines from its unix socket; when the
daemon is not running, frontends call the same Broker in their own process, so
both paths run exactly the same code.

Requests  {"v": 1, "op": "<op>", ...fields}
Responses {"v": 1, "ok": true, "result": {...}}
          {"v": 1, "ok": false, "error": {"code": "<code>", "message": "<text in the UI language>"}}
Messages are in the language the request asks for (settings.lang), else nlshd's own.
Ops: ping, suggest, explain, act, run, actions, warm, undo, history (README, "Protocol").
"""

import dataclasses
import os
import secrets
import threading
import time
from collections import Counter

from . import __version__
from . import i18n
from . import config as config_mod
from .actions import (CHANGE, CONFIRM, INFO, SAFE, ActionError, execute_plan, filter_launch_env, mentions_here,
                      named_files, runner_from_env)
from .client import ModelError, make_client
from .i18n import N_, _, _n

PROTOCOL = 1
TOKEN_TTL = 300.0
MAX_TOKENS = 64
MAX_TEXT = 2000
MAX_OUTPUT = 100_000

# Per-request settings a frontend may pass (its own config / NLSH_* / --model).
OVERRIDABLE = ("model", "action_model", "pipeline", "temperature", "max_tokens", "timeout", "json_mode",
               "excerpt_chars", "max_excerpts", "context_chars", "keep_alive", "lang", "chain_actions")
# Ops that call the model: a background warm-up gives way to them.
MODEL_OPS = ("suggest", "explain", "act")

REFUSAL = N_("I can't do that: this request does not match any of the defined desktop actions "
             "(list: nlsh actions).")


class RequestError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _norm_endpoint(url):
    return (url or "").strip().rstrip("/")


class Broker:
    def __init__(self, cfg, registry=None, ctx=None, runner=None, activated=False, client_factory=None,
                 warmer=None, journal=None):
        from . import backend, plugins
        from .journal import Journal
        be = backend.load()
        self.cfg = cfg
        self.client_factory = client_factory or make_client    # cfg -> chat client
        self.registry = registry or be.build_registry(plugin_dirs=plugins.default_dirs(cfg))
        self.ctx = ctx or be.SystemContext(search_url=cfg.search_url)
        self.runner = runner or runner_from_env()
        self.activated = activated
        self.warmer = warmer          # nlsh.warmup.Warmer in nlshd, None in-process
        if journal is None and cfg.history:
            journal = Journal(os.path.join(self.ctx.state_dir(), "journal.json"))
        self.journal = journal or None   # `ai undo` / `ai history`; None with history = false
        self.started = time.time()
        self.served = Counter()
        self._tokens = {}
        self._lock = threading.Lock()

    # -- plumbing ----------------------------------------------------------------
    def handle(self, request, debug=False):
        settings = request.get("settings") if isinstance(request, dict) else None
        lang = settings.get("lang") if isinstance(settings, dict) else None
        with i18n.use(lang if isinstance(lang, str) and lang else self.cfg.lang):
            return self._handle(request, debug)

    def _handle(self, request, debug):
        rid = request.get("id") if isinstance(request, dict) else None
        try:
            if not isinstance(request, dict):
                raise RequestError("bad_request", _("The request must be a JSON object."))
            if request.get("v") != PROTOCOL:
                raise RequestError("version", _("Unsupported protocol version: {got} (nlshd {version} "
                                                "expects version {protocol}).", got=repr(request.get("v")),
                                                version=__version__, protocol=PROTOCOL))
            op = request.get("op")
            handler = getattr(self, "op_" + op, None) if isinstance(op, str) and op.isidentifier() else None
            if handler is None:
                raise RequestError("unknown_op", _("Unknown request: {op}.", op=repr(op)))
            result = self._call(op, handler, request)
            with self._lock:
                self.served[op] += 1
            response = {"v": PROTOCOL, "ok": True, "result": result}
        except RequestError as exc:
            response = {"v": PROTOCOL, "ok": False, "error": {"code": exc.code, "message": exc.message}}
        except ModelError as exc:
            response = {"v": PROTOCOL, "ok": False, "error": {"code": "model", "message": str(exc)}}
        except KeyboardInterrupt:
            raise
        except Exception as exc:  # a bug must not take the daemon down
            if debug:
                raise
            response = {"v": PROTOCOL, "ok": False,
                        "error": {"code": "internal", "message": _("unexpected error: {kind}: {error}",
                                                                   kind=type(exc).__name__, error=exc)}}
        if rid is not None:
            response["id"] = rid
        return response

    def _call(self, op, handler, request):
        warmer = self.warmer if op in MODEL_OPS else None
        if warmer is None:
            return handler(request)
        warmer.request_started(op)
        result = None
        try:
            result = handler(request)
            return result
        finally:
            from . import act
            ok = isinstance(result, dict) and (op != "act" or "raw" in result)
            # The prompt the request used: every context sends the window's prompt unless the
            # terminal note is on (op_act), so that is the one now in the server's cache.
            context = request.get("context") if isinstance(request.get("context"), str) else None
            warmer.request_finished(op, ok, model=result.get("model") if ok and op == "act" else None,
                                    context=context if act.TERMINAL_MODE == "note" else None)

    def _cfg_for(self, request):
        settings = request.get("settings") or {}
        if not isinstance(settings, dict):
            raise RequestError("bad_request", _("'settings' must be an object."))
        endpoint = settings.get("endpoint")
        if endpoint is not None and _norm_endpoint(endpoint) != _norm_endpoint(self.cfg.endpoint):
            raise RequestError("endpoint_mismatch",
                               _("nlshd uses another model server ({endpoint}).", endpoint=self.cfg.endpoint))
        changes = {}
        for key in OVERRIDABLE:
            if key in settings and settings[key] is not None:
                kind = type(getattr(self.cfg, key))
                try:
                    changes[key] = config_mod._coerce(key, kind, settings[key])
                except (TypeError, ValueError):
                    raise RequestError("bad_request", _("Invalid setting: {key}", key=key)) from None
        cfg = dataclasses.replace(self.cfg, **changes) if changes else self.cfg
        cfg.timeout = max(1.0, cfg.timeout)
        return cfg

    @staticmethod
    def _text(request, key, limit=MAX_TEXT, required=True):
        value = request.get(key, "")
        if not isinstance(value, str):
            raise RequestError("bad_request", _("'{key}' must be text.", key=key))
        value = value.strip() if key == "text" else value
        if required and not value.strip():
            raise RequestError("bad_request", _("'{key}' is empty.", key=key))
        if len(value) > limit:
            raise RequestError("bad_request", _("'{key}' is too long (at most {limit} characters).",
                                                key=key, limit=limit))
        return value

    # -- ops -----------------------------------------------------------------------
    def op_ping(self, request):
        if "settings" in request:
            self._cfg_for(request)       # reports endpoint_mismatch like the other ops
        return {"protocol": PROTOCOL, "version": __version__, "pid": os.getpid(),
                "endpoint": self.cfg.endpoint, "model": self.cfg.model,
                "action_model": self.cfg.action_model or self.cfg.model,
                "uptime": round(time.time() - self.started, 1), "activated": self.activated,
                "served": dict(self.served)}

    @staticmethod
    def _shell(request):
        """(shell, ps_exe) of a suggest/explain request (0.7.0). Old frontends send neither: bash."""
        from .suggest import SHELLS
        shell = request.get("shell", "bash")
        if shell not in SHELLS:
            raise RequestError("bad_request", _("Invalid setting: {key}", key="shell"))
        ps_exe = request.get("ps_exe")
        if ps_exe is not None and (not isinstance(ps_exe, str) or len(ps_exe) > 1000 or "\0" in ps_exe):
            raise RequestError("bad_request", _("Invalid setting: {key}", key="ps_exe"))
        return shell, (ps_exe or None) if shell == "powershell" else None

    def op_suggest(self, request):
        from .suggest import suggest
        cfg = self._cfg_for(request)
        text = self._text(request, "text")
        cwd = request.get("cwd") if isinstance(request.get("cwd"), str) else None
        path = request.get("path") if isinstance(request.get("path"), str) else None
        shell, ps_exe = self._shell(request)
        if shell == "bash":          # exactly the 0.6.0 call
            sug = suggest(text, cfg, self.client_factory(cfg), cwd=cwd or None, search_path=path or None)
        else:
            sug = suggest(text, cfg, self.client_factory(cfg), cwd=cwd or None, search_path=path or None,
                          shell=shell, ps_exe=ps_exe)
        return sug.as_dict()

    def op_explain(self, request):
        from .explain import explain
        cfg = self._cfg_for(request)
        command = self._text(request, "command", limit=8000)
        output = self._text(request, "output", limit=MAX_OUTPUT, required=False)
        status = str(request.get("status", "?"))[:16]
        path = request.get("path") if isinstance(request.get("path"), str) else None
        shell, ps_exe = self._shell(request)
        if shell == "bash":
            return explain(command, status, output, cfg, self.client_factory(cfg), search_path=path or None)
        return explain(command, status, output, cfg, self.client_factory(cfg), search_path=path or None,
                       shell=shell, ps_exe=ps_exe)

    def op_actions(self, request):
        self.registry.refresh()
        return {"actions": self.registry.catalogue(self.ctx), "errors": list(self.registry.errors)}

    def op_warm(self, request):
        """A frontend is about to need the action prompt (the launcher window opened).
        Never waits for the model: the warm-up runs in nlshd's background."""
        from .act import DEFAULT
        if self.warmer is None:
            return {"state": "off"}
        return {"state": self.warmer.trigger(str(request.get("reason") or _("frontend"))[:40], contexts=(DEFAULT,))}

    def _check_pick(self, action_id, params, text, context):
        """(Action, validated params, preview) or ActionError."""
        from .act import TERMINAL
        action, clean = self.registry.validate(action_id, params, self.ctx)
        if action.veto is not None:
            reason = action.veto(clean, text)
            if reason:
                raise ActionError(reason)
        if context == TERMINAL and action.by_type:
            # Shell work the type-based file actions cannot express (eval: shell-intent).
            names = named_files(text)
            if names:
                raise ActionError(_("this action handles every file of one type, but the request names "
                                    "a file ({names}).", names=", ".join(names[:3])))
            if mentions_here(text):
                raise ActionError(_("this action works on the known folders, but the request is about "
                                    "the current directory."))
        if context == TERMINAL and action.terminal_rule is not None and action.terminal_rule(clean, text):
            raise ActionError(_("this looks like work for a shell command."))
        return action, clean, action.preview(clean, self.ctx)

    def op_act(self, request):
        from . import act
        from .act import CONTEXTS, DEFAULT, picks, select
        cfg = self._cfg_for(request)
        text = self._text(request, "text")
        context = request.get("context") or DEFAULT
        if context not in CONTEXTS:
            raise RequestError("bad_request", _("Invalid setting: {key}", key="context"))
        self.registry.refresh()
        started = time.monotonic()
        client = self.client_factory(cfg)
        data, reply, mode = select(text, cfg, client, self.registry, self.ctx,
                                   context=context if act.TERMINAL_MODE == "note" else DEFAULT)
        base = {"seconds": round(time.monotonic() - started, 3), "model": cfg.action_model or cfg.model,
                "structured": reply.structured, "raw": reply.text[:500], "usage": reply.usage, "mode": mode}
        if not isinstance(data, dict):
            return dict(base, status="none", message=_("I can't do that: the model's answer could not be "
                                                       "understood."))
        chosen = picks(data)
        if not chosen:
            return dict(base, status="none", message=_(REFUSAL))
        steps = []
        for n, (action_id, params) in enumerate(chosen, 1):
            try:
                action, clean, preview = self._check_pick(action_id, params, text, context)
            except ActionError as exc:
                reason = str(exc) if len(chosen) == 1 else _("step {n}: {reason}", n=n, reason=exc)
                return dict(base, status="none", message=_("I can't do that: {reason}", reason=reason),
                            rejected={"action": action_id, "params": params, "reason": str(exc)})
            steps.append((action, clean, preview))
        token = self._new_token({"kind": "act", "text": text, "steps": [(a.id, c) for a, c, _p in steps]})
        out = dict(base, status="ok", token=token, expires_in=int(TOKEN_TTL),
                   risk=CONFIRM if any(a.risk == CONFIRM for a, _c, _p in steps) else SAFE,
                   kind=INFO if all(a.kind == INFO for a, _c, _p in steps) else CHANGE,
                   steps=[{"action": a.id, "params": c, "title": a.title, "risk": a.risk, "kind": a.kind,
                           "preview": p} for a, c, p in steps])
        if len(steps) == 1:
            action, clean, preview = steps[0]
            return dict(out, action=action.id, params=clean, title=action.title, preview=preview)
        return dict(out, title=" + ".join(a.title for a, _c, _p in steps),
                    preview="\n".join(f"{a.title}: {p}" for a, _c, p in steps))

    def _display(self, steps):
        import shlex
        out = []
        for step in steps:
            if step.argv is not None and hasattr(self.runner, "wrap"):
                out.append(shlex.join(self.runner.wrap(step)))
            else:
                out.append(step.display())
        return out

    def op_run(self, request):
        self.registry.refresh()
        token = request.get("token")
        if token is not None:
            if not isinstance(token, str):
                raise RequestError("bad_request", _("'{key}' must be text.", key="token"))
            job = self._peek_token(token)
        else:
            job = {"kind": "act", "text": "", "steps": [(request.get("action"), request.get("params") or {})]}
        if job["kind"] == "undo":
            return self._run_undo(job, token, request)

        def refuse(exc):
            if token is not None:
                self._drop_token(token)
            return RequestError("action", _("I can't do that: {reason}", reason=exc))

        checked = []
        try:
            # Validate again: the system may have changed since `act` (app removed,
            # files moved), and requests by id+params never went through `act`.
            for action_id, params in job["steps"]:
                action, clean = self.registry.validate(action_id, params, self.ctx)
                checked.append((action, clean, action.preview(clean, self.ctx)))
        except ActionError as exc:
            raise refuse(exc) from None
        preview = " ".join(p for _a, _c, p in checked)
        dry_run = request.get("dry_run") is True
        if any(a.risk == CONFIRM for a, _c, _p in checked) and request.get("confirmed") is not True and not dry_run:
            raise RequestError("confirm_required", _("This action needs confirmation: {preview}", preview=preview))
        plans = []
        try:
            for action, clean, _p in checked:
                plans.append(action.plan(clean, self.ctx, self.runner))
        except ActionError as exc:
            raise refuse(exc) from None
        single = len(checked) == 1
        out = {"preview": preview, "kind": INFO if all(a.kind == INFO for a, _c, _p in checked) else CHANGE}
        if single:
            out.update(action=checked[0][0].id, params=checked[0][1])
        if dry_run:
            displays = []
            for (action, _c, _p), steps in zip(checked, plans):
                displays += self._display(steps) if action.kind != INFO else [_("(read-only) {how}",
                                                                                how=action.mechanism)]
            return dict(out, status="dry-run", steps=[s.as_dict() for steps in plans for s in steps],
                        display=displays, message=_("Dry run: nothing was run."))
        if token is not None:
            self._drop_token(token)        # single use, whatever the outcome
        env = filter_launch_env(request.get("env"))
        results, all_steps, skipped, messages, journal_steps = [], [], [], [], []
        failed = None
        for (action, clean, _p), steps in zip(checked, plans):
            if action.kind == INFO:
                try:
                    answer = action.answer(clean, self.ctx, self.runner)
                except ActionError as exc:
                    failed = _("The action failed: {error}", error=exc)
                    results.append({"action": action.id, "status": "failed", "message": failed})
                    break
                messages.append(answer)
                results.append({"action": action.id, "status": "done", "message": answer, "answer": answer})
                continue
            state = self._before(action, clean)
            result = execute_plan(steps, self.runner, env=env)
            all_steps += result["steps"]
            skipped += result["skipped"]
            if not result["ok"]:
                failed = _("The action failed: {error}", error=result["error"])
                results.append({"action": action.id, "status": "failed", "message": failed})
                break
            message = action.done(clean, self.ctx)
            if result["skipped"]:
                message += " " + _n("{n} file was skipped because it is already there: {names}.",
                                    "{n} files were skipped because they are already there: {names}.",
                                    len(result["skipped"]), names=", ".join(result["skipped"][:5]))
            messages.append(message)
            results.append({"action": action.id, "status": "done", "message": message})
            if action.after is not None:
                try:
                    state = action.after(clean, self.ctx, state, result, steps)
                except Exception:      # an undo record is never worth failing the action for
                    state = None
            journal_steps.append({"action": action.id, "params": clean, "message": message,
                                  "state": state if action.reversible else None})
        if journal_steps and self.journal is not None:
            try:
                self.journal.append(journal_steps, text=job.get("text") or "")
            except OSError:
                pass
        out.update(steps=all_steps, skipped=skipped)
        if not single:
            out["results"] = results
        if out["kind"] == INFO and not failed:
            out["answer"] = " ".join(messages)
        if failed:
            done_part = " ".join(messages)
            return dict(out, status="failed", message=(done_part + " " + failed).strip())
        return dict(out, status="done", message=" ".join(messages))

    def _before(self, action, clean):
        """What the action is about to change, for `ai undo` (None: not recorded)."""
        if action.before is None or self.journal is None:
            return None
        try:
            return action.before(clean, self.ctx, self.runner)
        except Exception:      # reading the old state must never stop the action
            return None

    # -- undo / history ------------------------------------------------------------------
    def _entry_text(self, entry):
        parts = [s.get("message") or s.get("action") or "?" for s in entry["steps"] if isinstance(s, dict)]
        return " ".join(str(p) for p in parts)

    def _undo_plan(self, entry):
        """[(Action, [Step], note)] that put the entry's changes back, newest first."""
        parts = []
        for s in reversed(entry["steps"]):
            if not isinstance(s, dict) or not isinstance(s.get("state"), dict):
                continue
            action = self.registry.get(s.get("action"))
            if action is None or action.revert is None:
                raise ActionError(_("The action '{action}' is not available any more.", action=s.get("action")))
            steps, note = action.revert(s["state"], self.ctx, self.runner)
            parts.append((action, steps, note))
        if not parts:
            raise ActionError(_("Nothing to undo."))
        return parts

    def _undo_preview(self, entry, parts):
        try:      # the journal is plain data (nlsh/journal.py): never trust its types
            when = time.strftime("%H:%M", time.localtime(float(entry.get("time") or 0)))
        except (TypeError, ValueError, OverflowError, OSError):
            when = "?"
        text = _("This will undo: {what} ({when})", what=self._entry_text(entry), when=when)
        notes = " ".join(note for _a, _s, note in parts if note)
        return text + (". " + notes if notes else ".")

    def op_undo(self, request):
        """Like `act` for the most recent action that can be undone: preview + token."""
        self._cfg_for(request)
        self.registry.refresh()
        if self.journal is None:
            return {"status": "none", "message": _("The action history is off (history = false).")}
        candidates = self.journal.candidates()
        if not candidates:
            return {"status": "none", "message": _("Nothing to undo.")}
        # A newer entry that can no longer be undone (its reminder already went off, its
        # files were moved again) must not block the ones before it: skip it, and say so.
        skipped, entry, parts = [], None, None
        for candidate in candidates:
            try:
                parts = self._undo_plan(candidate)
                entry = candidate
                break
            except ActionError as exc:
                skipped.append((candidate, exc))
        if entry is None:
            return {"status": "none", "message": _("Cannot undo: {reason}", reason=skipped[0][1])}
        preview = self._undo_preview(entry, parts)
        if skipped:
            preview = " ".join(_("Skipped (it cannot be undone any more): {what} - {reason}",
                                 what=self._entry_text(e), reason=exc) for e, exc in skipped) + " " + preview
        token = self._new_token({"kind": "undo", "entry": entry["id"]})
        return {"status": "ok", "kind": "undo", "title": _("Undo"), "preview": preview, "token": token,
                "expires_in": int(TOKEN_TTL),
                "risk": CONFIRM if any(a.risk == CONFIRM for a, _s, _n in parts) else SAFE,
                "entry": entry["id"]}

    def _run_undo(self, job, token, request):
        entry = self.journal.get(job["entry"]) if self.journal is not None else None
        try:
            if entry is None or entry.get("undone"):
                raise ActionError(_("Nothing to undo."))
            parts = self._undo_plan(entry)
            preview = self._undo_preview(entry, parts)
        except ActionError as exc:
            if token is not None:
                self._drop_token(token)
            raise RequestError("action", _("Cannot undo: {reason}", reason=exc)) from None
        dry_run = request.get("dry_run") is True
        risky = any(a.risk == CONFIRM for a, _s, _n in parts)
        if risky and request.get("confirmed") is not True and not dry_run:
            raise RequestError("confirm_required", _("This action needs confirmation: {preview}", preview=preview))
        steps = [s for _a, ss, _n in parts for s in ss]
        out = {"kind": "undo", "preview": preview}
        if dry_run:
            return dict(out, status="dry-run", steps=[s.as_dict() for s in steps], display=self._display(steps),
                        message=_("Dry run: nothing was run."))
        if token is not None:
            self._drop_token(token)
        result = execute_plan(steps, self.runner)
        out.update(steps=result["steps"], skipped=result["skipped"])
        if not result["ok"]:
            return dict(out, status="failed", message=_("The undo failed: {error}", error=result["error"]))
        self.journal.mark_undone(entry["id"])
        return dict(out, status="done", message=_("Undone: {what}", what=self._entry_text(entry)))

    def op_history(self, request):
        self._cfg_for(request)
        self.registry.refresh()
        if self.journal is None:
            return {"entries": [], "enabled": False}
        limit = request.get("limit") if isinstance(request.get("limit"), int) else 20
        out = []
        for e in reversed(self.journal.entries()[-max(1, min(limit, 50)):]):
            steps = [{"action": s.get("action"),
                      "title": self.registry.get(s.get("action")).title if self.registry.get(s.get("action"))
                      else s.get("action"),
                      "message": s.get("message") or "", "reversible": bool(s.get("state"))}
                     for s in e["steps"] if isinstance(s, dict)]
            out.append({"id": e.get("id"), "time": e.get("time"), "text": e.get("text") or "", "steps": steps,
                        "undone": e.get("undone")})
        next_undo = None          # what `undo` would revert now (newer moot entries are skipped)
        for candidate in self.journal.candidates():
            try:
                self._undo_plan(candidate)
            except ActionError:
                continue
            next_undo = candidate.get("id")
            break
        return {"entries": out, "enabled": True, "next_undo": next_undo}

    # -- tokens ----------------------------------------------------------------------
    def _new_token(self, job):
        """job: {"kind": "act", "text", "steps": [(action id, params)]} or {"kind": "undo", "entry": id}."""
        token = secrets.token_urlsafe(18)
        now = time.monotonic()
        with self._lock:
            for key in [k for k, v in self._tokens.items() if now - v[1] > TOKEN_TTL]:
                del self._tokens[key]
            while len(self._tokens) >= MAX_TOKENS:
                del self._tokens[min(self._tokens, key=lambda k: self._tokens[k][1])]
            self._tokens[token] = (job, now)
        return token

    def _peek_token(self, token):
        with self._lock:
            entry = self._tokens.get(token)
            if entry is None or time.monotonic() - entry[1] > TOKEN_TTL:
                self._tokens.pop(token, None)
                raise RequestError("token", _("This suggestion is no longer valid (it expired or was "
                                              "already used); write the request again."))
            job = dict(entry[0])
            if job["kind"] == "act":
                job["steps"] = [(a, dict(p)) for a, p in job["steps"]]
            return job

    def _drop_token(self, token):
        with self._lock:
            self._tokens.pop(token, None)
