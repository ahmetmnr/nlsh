"""Model access. Everything that talks to the language model goes through here.

It speaks the OpenAI-compatible /v1/chat/completions protocol over HTTP
(Ollama, llama.cpp llama-server, ...). In level 2 the nlshd daemon uses this
same client; frontends reach the daemon through nlsh/service.py, which falls
back to calling this client in-process when the daemon is not running.
"""

import http.client
import json
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import keep_alive_value
from .i18n import _

_THINK_RE = re.compile(r"<think>.*?(</think>|$)", re.S)

# Servers that refused the Ollama-specific "keep_alive" field (base URL -> True).
_NO_KEEP_ALIVE = set()


class ModelError(Exception):
    """A failure the user should see. The message is Turkish and self-contained."""


class Cancelled(Exception):
    """A request given up on purpose (CancelToken.cancel)."""


class _SchemaRejected(Exception):
    """The server refused response_format=json_schema (older llama-server, other servers)."""


class _KeepAliveRejected(Exception):
    """The server refused the keep_alive field (not Ollama and strict about unknown fields)."""


class CancelToken:
    """Lets another thread abort a request made with post_json() at once: closing
    the socket makes the blocked read fail, and the server sees the client go away."""

    def __init__(self):
        self._lock = threading.Lock()
        self._conn = None
        self.cancelled = False

    def _attach(self, conn):
        with self._lock:
            if self.cancelled:
                raise Cancelled()
            self._conn = conn

    def _detach(self):
        with self._lock:
            self._conn = None

    def cancel(self):
        with self._lock:
            self.cancelled = True
            conn = self._conn
        if conn is not None and conn.sock is not None:
            try:
                conn.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            if sys.platform == "win32":
                # On Windows a shutdown does not wake a recv() blocked in another thread;
                # closing the socket handle does (closesocket aborts pending calls).
                # socket.close() would wait for the response's file object, hence the
                # real close; a second close later is a no-op.
                try:
                    socket.socket._real_close(conn.sock)
                except (OSError, AttributeError):
                    pass


def _interruptible(call, cancel):
    """Windows (0.7.0): Ctrl+C does not interrupt a blocking socket read there, so the
    main thread waits for the request in short steps (interruptible) while a worker
    thread makes it; Ctrl+C cancels the request and propagates as KeyboardInterrupt."""
    token = cancel or CancelToken()
    box = {}

    def run():
        try:
            box["value"] = call(token)
        except BaseException as exc:  # handed over to the waiting thread
            box["error"] = exc

    worker = threading.Thread(target=run, name="nlsh-request", daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            worker.join(0.1)
    except KeyboardInterrupt:
        token.cancel()
        raise
    if "error" in box:
        raise box["error"]
    return box["value"]


def post_json(url, body, headers, timeout, cancel=None):
    """POST a JSON body with http.client (cancellable from another thread through
    `cancel`). Returns the parsed reply; raises Cancelled, ModelError-free
    exceptions for the caller to map: OSError, http.client.HTTPException,
    _HttpStatus."""
    if sys.platform == "win32" and threading.current_thread() is threading.main_thread():
        return _interruptible(lambda token: _post_json(url, body, headers, timeout, token), cancel)
    return _post_json(url, body, headers, timeout, cancel)


def _post_json(url, body, headers, timeout, cancel=None):
    parts = urllib.parse.urlsplit(url)
    conn_cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = conn_cls(parts.hostname, parts.port, timeout=timeout)
    path = parts.path + (f"?{parts.query}" if parts.query else "")
    try:
        if cancel is not None:
            cancel._attach(conn)
        conn.connect()
        if cancel is not None and cancel.cancelled:
            raise Cancelled()
        conn.request("POST", path, body=json.dumps(body).encode("utf-8"), headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status != 200:
            raise _HttpStatus(resp.status, raw.decode("utf-8", "replace"))
        return json.loads(raw.decode("utf-8", "replace"))
    except (OSError, http.client.HTTPException, ValueError):
        if cancel is not None and cancel.cancelled:
            raise Cancelled() from None
        raise
    finally:
        if cancel is not None:
            cancel._detach()
        conn.close()


class _HttpStatus(Exception):
    def __init__(self, code, detail):
        super().__init__(f"HTTP {code}")
        self.code = code
        self.detail = detail


class ChatResult:
    __slots__ = ("text", "seconds", "usage", "structured")

    def __init__(self, text, seconds, usage=None):
        self.text = text
        self.seconds = seconds
        self.usage = usage or {}
        self.structured = False


class HttpChatClient:
    """Minimal OpenAI-compatible chat client using only urllib."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.base = cfg.endpoint.rstrip("/")
        # Never route the local model through an HTTP proxy from the environment.
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _headers(self):
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.cfg.api_key:
            headers["Authorization"] = "Bearer " + self.cfg.api_key
        return headers

    def _request(self, method, path, body=None, timeout=None):
        url = self.base + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers=self._headers())
        timeout = self.cfg.timeout if timeout is None else timeout
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")
            except Exception:
                pass
            self._raise_rejections(body, exc.code, detail)
            raise self._http_error(exc.code, detail) from None
        except urllib.error.URLError as exc:
            reason = exc.reason
            if isinstance(reason, (socket.timeout, TimeoutError)):
                raise self._timeout_error(timeout) from None
            raise self._connect_error() from None
        except (socket.timeout, TimeoutError):
            raise self._timeout_error(timeout) from None
        except (ConnectionError, OSError, http.client.HTTPException) as exc:
            raise ModelError(_("Lost the connection to the model server ({url}): {error}",
                               url=self.base, error=exc)) from None
        try:
            return json.loads(raw.decode("utf-8", "replace"))
        except ValueError:
            raise ModelError(_("The model server sent an answer that could not be understood ({url}).",
                               url=url)) from None

    @staticmethod
    def _raise_rejections(body, code, detail):
        if not body or code not in (400, 422, 501):
            return
        if "keep_alive" in body and re.search(r"keep_alive", detail, re.I):
            raise _KeepAliveRejected() from None
        asked_schema = "json_schema" in json.dumps(body.get("response_format", ""))
        if asked_schema and re.search(r"schema|response_format|grammar", detail, re.I):
            raise _SchemaRejected() from None

    def _connect_error(self):
        return ModelError(_("Cannot reach the model server ({url}): is Ollama running? "
                            "To set it up and check: nlsh setup", url=self.base))

    def _timeout_error(self, timeout):
        return ModelError(_("The model did not answer within {seconds} seconds. The model may be too big "
                            "or the server busy; you can raise the 'timeout' setting.", seconds=f"{timeout:g}"))

    def _http_error(self, code, detail):
        low = detail.lower()
        if code == 404 and "model" in low:
            # Ollama: {"error": {"message": "model \"x\" not found, try pulling it first"}}
            match = re.search(r"model \\?['\"]([^'\"\\]+)\\?['\"] not found", detail)
            name = match.group(1) if match else self.cfg.model
            return ModelError(_("The model is not installed: {name}. To download it: nlsh setup "
                                "(or ollama pull {name})", name=name))
        if code == 404:
            return ModelError(_("Endpoint not found ({url}/chat/completions). The 'endpoint' setting "
                                "must end in .../v1 (e.g. http://localhost:11434/v1).", url=self.base))
        if code in (401, 403):
            return ModelError(_("The model server refused the request (authorisation). Check the 'api_key' setting."))
        short = re.sub(r"\s+", " ", detail).strip()[:200]
        return ModelError(_("The model server returned an error (HTTP {code}): {detail}", code=code, detail=short))

    def _body(self, messages, max_tokens, json_mode, temperature, schema, model):
        body = {
            "model": model or self.cfg.model,
            "messages": messages,
            "temperature": self.cfg.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.cfg.max_tokens,
            "stream": False,
        }
        # Ollama's OpenAI-compatible endpoint honours a top-level keep_alive (checked
        # against Ollama 0.40.18: /api/ps shows the new expiry); others ignore it.
        if self.cfg.keep_alive and self.base not in _NO_KEEP_ALIVE:
            body["keep_alive"] = keep_alive_value(self.cfg.keep_alive)
        if schema is not None:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "nlsh", "strict": True, "schema": schema}}
        elif self.cfg.json_mode if json_mode is None else json_mode:
            body["response_format"] = {"type": "json_object"}
        return body

    def _post_chat(self, body):
        """POST with the two fallbacks: no keep_alive for servers that refuse it,
        plain JSON mode for servers without structured output."""
        for _attempt in range(3):
            try:
                return self._request("POST", "/chat/completions", body)
            except _KeepAliveRejected:
                _NO_KEEP_ALIVE.add(self.base)
                body.pop("keep_alive", None)
            except _SchemaRejected:
                body["response_format"] = {"type": "json_object"}
        return self._request("POST", "/chat/completions", body)

    def chat(self, messages, max_tokens=None, json_mode=None, temperature=None, schema=None, model=None):
        """schema: a JSON schema the reply must follow (OpenAI-style structured output;
        Ollama and llama-server turn it into a sampling grammar). If the server rejects
        it, the request is repeated in plain JSON mode and ChatResult.structured is False."""
        body = self._body(messages, max_tokens, json_mode, temperature, schema, model)
        start = time.monotonic()
        data = self._post_chat(body)
        structured = (body.get("response_format") or {}).get("type") == "json_schema"
        elapsed = time.monotonic() - start
        try:
            message = data["choices"][0]["message"]
            text = message.get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ModelError(_("The model server's answer has no 'choices' field.")) from None
        result = ChatResult(strip_thinking(text), elapsed, data.get("usage"))
        result.structured = structured
        return result

    def warm(self, messages, schema=None, model=None, cancel=None, timeout=None):
        """Have the server process `messages` and generate one token, so their prefix
        sits in its prompt cache. Cancellable from another thread (CancelToken).
        Returns the reply's usage dict. Raises Cancelled or ModelError."""
        body = self._body(messages, 1, None, 0.0, schema, model)
        timeout = max(self.cfg.timeout, 120.0) if timeout is None else timeout
        for _attempt in range(3):
            try:
                data = post_json(self.base + "/chat/completions", body, self._headers(), timeout, cancel=cancel)
                return data.get("usage") or {}
            except _HttpStatus as exc:
                try:
                    self._raise_rejections(body, exc.code, exc.detail)
                except _KeepAliveRejected:
                    _NO_KEEP_ALIVE.add(self.base)
                    body.pop("keep_alive", None)
                    continue
                except _SchemaRejected:
                    body["response_format"] = {"type": "json_object"}
                    continue
                raise self._http_error(exc.code, exc.detail) from None
            except (socket.timeout, TimeoutError):
                raise self._timeout_error(timeout) from None
            except ConnectionRefusedError:
                raise self._connect_error() from None
            except (OSError, http.client.HTTPException, ValueError) as exc:
                raise ModelError(_("Lost the connection to the model server ({url}): {error}",
                                   url=self.base, error=exc)) from None
        raise ModelError(_("The model server did not accept the warm-up request."))

    def list_models(self, timeout=5.0):
        data = self._request("GET", "/models", timeout=timeout)
        try:
            return [item["id"] for item in data.get("data", [])]
        except (TypeError, KeyError, AttributeError):
            return []


def strip_thinking(text):
    """Remove <think>...</think> blocks some models emit before the answer."""
    return _THINK_RE.sub("", text or "").strip()


def make_client(cfg):
    scheme = urllib.parse.urlsplit(cfg.endpoint).scheme.lower()
    if scheme in ("http", "https"):
        return HttpChatClient(cfg)
    if scheme == "unix":
        raise ModelError(_("'endpoint' is the http address of the model server; for the level 2 service "
                           "(nlshd) use the 'socket' and 'daemon' settings."))
    raise ModelError(_("Invalid 'endpoint' setting: {value} (expected http://...).", value=repr(cfg.endpoint)))


def parse_json_reply(text):
    """Best-effort extraction of a JSON object from a model reply. Returns dict or None."""
    if not text:
        return None
    text = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    if fence:
        text = fence.group(1)
    try:
        value = json.loads(text)
        return value if isinstance(value, dict) else None
    except ValueError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            value = json.loads(text[start:end + 1])
            return value if isinstance(value, dict) else None
        except ValueError:
            return None
    return None
