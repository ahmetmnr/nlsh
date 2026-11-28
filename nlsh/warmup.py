"""Background warm-up of the desktop-action prompt inside nlshd.

On a CPU the action prompt (~1,400 tokens: rules, actions, folders, installed
applications, few-shot turns) costs 20-30 s whenever the model server has to
process it from scratch, against ~2 s when its prompt cache already holds it.
The cache is empty after the model was (re)loaded and stale after the
application list changed. The Warmer sends that exact prefix once, with a
one-token answer, while nobody is waiting:

  * when nlshd starts, when the launcher window opens (op "warm"), and when the
    prefix changed (applications installed/removed, checked once a minute;
    only if the model is still loaded, so a warm-up never loads it by itself);
  * only after `idle_delay` seconds without a model request in flight;
  * a frontend request (suggest/explain/act) cancels a warm-up in flight at once
    (its socket is closed; the server drops it after the batch it is in), and the
    server keeps the part already processed, so an act request still reuses it.
    After `max_attempts` interruptions the warm-up gives up until the next trigger.

Nothing here blocks a request: the warm-up runs on its own thread and holds no
lock while it talks to the model server. Off-switch: warmup = false.
"""

import json
import threading
import time
import urllib.error
import urllib.request
from collections import Counter

from . import act
from .client import Cancelled, CancelToken, make_client
from .config import keep_alive_seconds
from .i18n import _, _n

MODEL_OPS = ("suggest", "explain", "act")
WARM_TEXT = "."          # stands in for the user's sentence; only the prefix matters


def warm_messages(registry, ctx, context=act.DEFAULT):
    return act.prefix_messages(registry, ctx, context) + [{"role": "user", "content": WARM_TEXT}]


def prompt_contexts():
    """The action prompts nlshd keeps warm: one, which the window and `ai <sentence>`
    share, unless the terminal note (act.TERMINAL_MODE "note") gives the terminal its
    own (sent last)."""
    return (act.DEFAULT, act.TERMINAL) if act.TERMINAL_MODE == "note" else (act.DEFAULT,)


class Warmer:
    """`contexts`: the action-prompt contexts (nlsh/act.py) this warmer keeps warm, in
    the order they are sent; nlshd uses (default, terminal): the window's prompt and
    the one `ai <sentence>` uses, which share everything but the terminal note."""

    def __init__(self, cfg, registry, ctx, client_factory=None, log=None, idle_delay=2.0, poll=60.0,
                 max_attempts=3, fresh_for=60.0, contexts=(act.DEFAULT,)):
        self.cfg = cfg
        self.registry = registry
        self.ctx = ctx
        self.client_factory = client_factory or make_client
        self.log = log or (lambda message: None)
        self.idle_delay = idle_delay
        self.poll = poll
        self.max_attempts = max_attempts
        self.fresh_for = fresh_for          # a prefix warmed this recently is not sent again
        self.contexts = tuple(contexts)
        self.stats = Counter()
        self._cond = threading.Condition()
        self._busy = 0
        self._last_activity = time.monotonic() - idle_delay
        self._want = None                   # reason of the warm-up wanted, or None
        self._want_contexts = set()
        self._attempts = 0
        self._cancel = None                 # CancelToken of the warm-up in flight
        self._warm = {}                     # context -> (fingerprint known to be cached, when)
        self._last_error = None
        self._stop = False
        self._thread = None

    # -- public --------------------------------------------------------------------
    @property
    def model(self):
        return self.cfg.action_model or self.cfg.model

    def start(self):
        self._thread = threading.Thread(target=self._loop, name="nlshd-warmup", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        with self._cond:
            self._stop = True
            token = self._cancel
            self._cond.notify_all()
        if token is not None:
            token.cancel()
        if self._thread is not None:
            self._thread.join(5)

    def trigger(self, reason, contexts=None):
        """Ask for a warm-up as soon as nlshd is idle. `reason` is shown in the log
        line as it is (already in the log's language). `contexts`: which prompts
        (default: all of this warmer's). Returns the state as a word."""
        wanted = [c for c in self.contexts if contexts is None or c in contexts] or list(self.contexts)
        fps = {c: self._fingerprint(context=c) for c in wanted}   # may rescan .desktop files: not under the lock
        with self._cond:
            if self._cancel is not None:
                return "running"
            stale = {c for c in wanted if not self._is_fresh(fps[c], c)}
            if not stale:
                return "warm"
            if self._want is None:
                self._want = reason
                self._attempts = 0
            self._want_contexts |= stale
            self._cond.notify_all()
            return "queued"

    def request_started(self, op):
        if op not in MODEL_OPS:
            return
        with self._cond:
            self._busy += 1
            self._last_activity = time.monotonic()
            token = self._cancel
        if token is not None:
            token.cancel()

    def request_finished(self, op, ok, model=None, context=None):
        if op not in MODEL_OPS:
            return
        context = context or act.DEFAULT
        fp = None
        if op == "act" and ok and (model or self.model) == self.model and context in self.contexts:
            fp = self._fingerprint(model, context)
        with self._cond:
            self._busy = max(0, self._busy - 1)
            self._last_activity = time.monotonic()
            if fp is not None:        # the act request itself just processed this prefix
                self._warm[context] = (fp, time.monotonic())
                self._want_contexts.discard(context)
                if not self._want_contexts:
                    self._want = None
            self._cond.notify_all()

    def warm_now(self, reason, contexts=None):
        """One warm-up right now, on this thread (tests and eval/probe_latency.py).
        Returns "done", "cancelled", "failed: ..." or "warm"."""
        return self._run_once(reason, force=True, contexts=list(contexts or self.contexts))

    # -- internals -------------------------------------------------------------------
    def _fingerprint(self, model=None, context=act.DEFAULT):
        try:
            return act.fingerprint(self.registry, self.ctx, model or self.model, context)
        except Exception:      # a broken .desktop file must not take the thread down
            return None

    def _is_fresh(self, fp, context=act.DEFAULT):
        known, at = self._warm.get(context, (None, 0.0))
        if fp is None or fp != known:
            return False
        age = time.monotonic() - at
        limit = keep_alive_seconds(self.cfg.keep_alive)
        return age < self.fresh_for and (limit is None or age < limit)

    def _loop(self):
        next_poll = time.monotonic() + self.poll
        while True:
            with self._cond:
                reason = None
                while not self._stop:
                    now = time.monotonic()
                    idle_for = now - self._last_activity
                    if self._want is not None and self._busy == 0 and idle_for >= self.idle_delay:
                        reason = self._want
                        break
                    if now >= next_poll:
                        break
                    wait = next_poll - now
                    if self._want is not None and self._busy == 0:
                        wait = min(wait, self.idle_delay - idle_for)
                    self._cond.wait(max(0.05, wait))
                if self._stop:
                    return
            if reason is None:
                next_poll = time.monotonic() + self.poll
                self._check_for_changes()
                continue
            if self._run_once(reason) == "running":     # a warm_now() on another thread
                time.sleep(0.5)

    def _check_for_changes(self):
        """Applications installed or removed: the cached prefix no longer matches."""
        with self._cond:
            known = {c: fp for c, (fp, _at) in self._warm.items() if fp is not None}
        changed = [c for c, fp in known.items() if self._fingerprint(context=c) not in (None, fp)]
        if not changed:
            return
        if not self._model_loaded():
            with self._cond:
                for c in changed:           # it will be processed with the next request anyway
                    self._warm.pop(c, None)
            return
        with self._cond:
            if self._want is None:
                self._want = _("application list changed")
                self._attempts = 0
            self._want_contexts |= set(changed)
            self._cond.notify_all()

    def _model_loaded(self):
        """Ollama: is the model in /api/ps? Other servers keep their one model loaded."""
        root = self.cfg.endpoint.rstrip("/")
        if root.endswith("/v1"):
            root = root[:-3]
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(root + "/api/ps", timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError:
            return True
        except (OSError, ValueError):
            return False
        names = {m.get("name") for m in data.get("models", [])} | {m.get("model") for m in data.get("models", [])}
        return self.model in names

    def _run_once(self, reason, force=False, contexts=None):
        """Warms the wanted contexts in order; stops at the first one that does not
        finish (cancelled, failed, another warm-up running)."""
        with self._cond:
            if contexts is None:
                contexts = [c for c in self.contexts if c in self._want_contexts]
            if not contexts:
                self._want = None
                return "warm"
        result = "warm"
        for context in contexts:
            result = self._warm_one(reason, context, force)
            if result not in ("done", "warm"):
                break
        return result

    def _settled(self, context):
        """(under the lock) `context` needs no warm-up any more."""
        self._want_contexts.discard(context)
        if not self._want_contexts:
            self._want = None

    def _warm_one(self, reason, context, force):
        fp = self._fingerprint(context=context)
        token = CancelToken()
        with self._cond:
            if not force and self._is_fresh(fp, context):
                self._settled(context)
                return "warm"
            if self._cancel is not None:
                return "running"
            self._cancel = token
        if context != act.DEFAULT:
            reason = _("{reason}; terminal prompt", reason=reason)
        self.stats["started"] += 1
        started = time.monotonic()
        try:
            client = self.client_factory(self.cfg)
            usage = client.warm(warm_messages(self.registry, self.ctx, context), schema=self.registry.schema(self.ctx),
                                model=self.cfg.action_model or None, cancel=token)
        except Cancelled:
            self.stats["cancelled"] += 1
            with self._cond:
                self._cancel = None
                self._attempts += 1
                gave_up = self._attempts >= self.max_attempts
                if gave_up or force:
                    self._want = None
                    self._want_contexts.clear()
            if gave_up:
                self.log(_("action prompt warm-up interrupted by a request ({reason}); left until the next "
                           "trigger", reason=reason))
            else:
                self.log(_("action prompt warm-up interrupted by a request ({reason})", reason=reason))
            return "cancelled"
        except Exception as exc:   # ModelError and anything else: the thread must not die
            self.stats["failed"] += 1
            message = str(exc) or type(exc).__name__
            with self._cond:
                self._cancel = None
                self._want = None
                self._want_contexts.clear()
                repeat = message == self._last_error
                self._last_error = message
            if not repeat:
                self.log(_("could not warm up the action prompt ({reason}): {error}", reason=reason,
                           error=message))
            return "failed: " + message
        seconds = time.monotonic() - started
        with self._cond:
            self._cancel = None
            self._warm[context] = (fp, time.monotonic())
            self._settled(context)
            self._last_error = None
        self.stats["done"] += 1
        usage = usage or {}
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        tokens = usage.get("prompt_tokens")
        detail = [_n("{n} token", "{n} tokens", tokens)] if tokens else []
        if cached is not None:
            detail.append(_("{n} from the cache", n=cached))
        self.log(_("action prompt warmed up ({reason}): {seconds:.1f} s{detail}", reason=reason, seconds=seconds,
                   detail="".join(", " + d for d in detail)))
        return "done"
