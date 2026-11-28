"""A stub OpenAI-compatible server for tests (no model needed).

Rules decide the reply for each request:
    {"stage": "plan"|"gen"|"retry"|"explain"|"act"|"any", "match": "substring of the
     last user message", "max_tokens": N (only requests asking for N tokens, e.g. 1 =
     nlshd's warm-up), "reply": <str or JSON-able object>, "delay": seconds,
     "status": http status, "reject_schema": true (answer HTTP 400 to
     response_format json_schema, like a server without structured output),
     "reject_keep_alive": true (HTTP 400 to requests carrying keep_alive)}
The first matching rule wins; otherwise a stage default is returned.
"act" is the level-2 action selector (nlsh/act.py).

With ollama=True it also answers a few native Ollama endpoints: GET /api/version,
/api/tags, /api/ps (models in `loaded`), POST /api/pull (streams progress, then
adds the model; `pull_error` makes it fail).

Standalone:  python3 tests/stub_server.py --rules rules.json --port-file F [--log F]
"""

import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DEFAULTS = {
    "plan": {"commands": [], "keywords": []},
    "gen": {"command": "", "note": "stub: eşleşen kural yok"},
    "retry": {"command": "", "note": "stub: eşleşen kural yok"},
    "explain": {"cause": "stub: açıklama", "fix": "stub: öneri", "command": ""},
    "act": {"action": "none", "params": {}},
}


def stage_of(messages):
    system = next((m.get("content", "") for m in messages if m.get("role") == "system"), "")
    last = messages[-1].get("content", "") if messages else ""
    if "action selector" in system:
        return "act"
    if '"keywords"' in system:
        return "plan"
    if '"cause"' in system:
        return "explain"
    if last.startswith("That command cannot be used"):
        return "retry"
    return "gen"


class StubState:
    def __init__(self, rules=None, models=None, log_path=None, ollama=False, loaded=None, pull_error=None):
        self.rules = list(rules or [])
        self.models = list(models or ["stub-model"])
        self.requests = []
        self.log_path = log_path
        self.ollama = ollama
        self.loaded = list(loaded or [])
        self.pull_error = pull_error
        self.lock = threading.Lock()

    def reply_for(self, body):
        messages = body.get("messages") or []
        stage = stage_of(messages)
        last = messages[-1].get("content", "") if messages else ""
        # For retries, match against the original request text too.
        haystack = last
        if stage == "retry":
            haystack = "\n".join(m.get("content", "") for m in messages if m.get("role") == "user")
        for rule in self.rules:
            if rule.get("stage", "any") not in ("any", stage):
                continue
            if "max_tokens" in rule and body.get("max_tokens") != rule["max_tokens"]:
                continue
            if rule.get("match", "") in haystack:
                return stage, rule
        return stage, {"reply": DEFAULTS[stage]}


def make_handler(state):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _send(self, status, payload):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            try:
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass  # client gave up (timeout tests)

        def do_GET(self):
            path = self.path.rstrip("/")
            if path.endswith("/models"):
                self._send(200, {"object": "list",
                                 "data": [{"id": m, "object": "model"} for m in state.models]})
            elif state.ollama and path == "/api/version":
                self._send(200, {"version": "0.0.0-stub"})
            elif state.ollama and path == "/api/tags":
                self._send(200, {"models": [{"name": m, "model": m, "size": 1000} for m in state.models]})
            elif state.ollama and path == "/api/ps":
                self._send(200, {"models": [{"name": m, "model": m} for m in state.loaded]})
            else:
                self._send(404, {"error": "not found"})

        def _pull(self, body):
            name = body.get("model") or body.get("name")
            with state.lock:
                state.requests.append({"stage": "pull", "body": body})
            lines = [{"status": "pulling manifest"}]
            if state.pull_error:
                lines.append({"error": state.pull_error})
            else:
                lines += [{"status": "pulling abc", "digest": "sha256:abc", "total": 2000, "completed": c}
                          for c in (0, 1000, 2000)]
                lines += [{"status": "verifying sha256 digest"}, {"status": "success"}]
            data = b"".join(json.dumps(x).encode() + b"\n" for x in lines)
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
            if not state.pull_error and name not in state.models:
                state.models.append(name)

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except ValueError:
                self._send(400, {"error": "bad json"})
                return
            if state.ollama and self.path.rstrip("/") == "/api/pull":
                self._pull(body)
                return
            if not self.path.rstrip("/").endswith("/chat/completions"):
                self._send(404, {"error": "not found"})
                return
            stage, rule = state.reply_for(body)
            with state.lock:
                state.requests.append({"stage": stage, "body": body})
                if state.log_path:
                    with open(state.log_path, "a", encoding="utf-8") as fh:
                        fh.write(json.dumps({"stage": stage, "body": body}, ensure_ascii=False) + "\n")
            if body.get("model") not in state.models:
                self._send(404, {"error": {"message": f"model '{body.get('model')}' not found"}})
                return
            if rule.get("delay"):
                time.sleep(float(rule["delay"]))
            if rule.get("reject_keep_alive") and "keep_alive" in body:
                self._send(400, {"error": {"message": "Unrecognized request argument supplied: keep_alive"}})
                return
            fmt = (body.get("response_format") or {}).get("type")
            if rule.get("reject_schema") and fmt == "json_schema":
                self._send(400, {"error": {"message": "invalid response_format: json_schema is not supported"}})
                return
            status = int(rule.get("status", 200))
            if status != 200:
                self._send(status, {"error": {"message": rule.get("reply", "stub error")}})
                return
            reply = rule.get("reply", "")
            content = reply if isinstance(reply, str) else json.dumps(reply, ensure_ascii=False)
            self._send(200, {
                "id": "stub", "object": "chat.completion", "model": body.get("model"),
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
            })

    return Handler


class StubServer:
    """Context manager running the stub on 127.0.0.1 in a background thread."""

    def __init__(self, rules=None, models=None, log_path=None, **ollama):
        self.state = StubState(rules, models, log_path, **ollama)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.state))
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/v1"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        return False

    @property
    def requests(self):
        return self.state.requests


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rules", default="")
    ap.add_argument("--models", default="stub-model")
    ap.add_argument("--port-file", required=True)
    ap.add_argument("--log", default="")
    args = ap.parse_args()
    rules = []
    if args.rules:
        with open(args.rules, encoding="utf-8") as fh:
            rules = json.load(fh)
    state = StubState(rules, args.models.split(","), args.log or None)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    httpd.daemon_threads = True
    tmp = args.port_file + ".tmp"
    with open(tmp, "w") as fh:
        fh.write(str(httpd.server_address[1]))
    os.replace(tmp, args.port_file)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
