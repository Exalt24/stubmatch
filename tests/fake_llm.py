"""A stand-in for an OpenAI-compatible chat completions endpoint (Groq's documented shape), run on localhost.

Written from the public API reference, not from a recording: POST /chat/completions with a Bearer key, a JSON body with
`model` and a non-empty `messages` list of {role, content}, answered with {id, object, created, model, choices[{index,
message{role, content}, finish_reason}], usage}. Errors use {"error": {"message", "type", "code"}} with the HTTP status
(401 bad key, 400 bad request, 429 rate limit, 500 server). Replies come from a script the test sets up, in order.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GOOD_KEY = "test-key-not-a-secret"


def completion(content: str, finish_reason: str = "stop") -> tuple[int, dict]:
    return 200, {
        "id": "chatcmpl-test", "object": "chat.completion", "created": 1760000000, "model": "stand-in",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": finish_reason}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
    }


def error(status: int, message: str, kind: str = "invalid_request_error") -> tuple[int, dict]:
    return status, {"error": {"message": message, "type": kind, "code": str(status)}}


class StandIn:
    def __init__(self, script=None):
        self.script = list(script or [])
        self.requests: list[dict] = []
        self.delay = 0.0  # seconds the server holds a request before it answers (a slow provider)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                raw = self.rfile.read(length)
                outer.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "type": self.headers.get("Content-Type"), "raw": raw})
                if outer.delay:
                    threading.Event().wait(outer.delay)
                status, body = outer.respond(self.path, self.headers, raw)
                data = json.dumps(body).encode("utf-8")
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except (ConnectionError, OSError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=0.02), daemon=True)

    def respond(self, path, headers, raw):
        if path != "/v1/chat/completions":
            return error(404, f"unknown route {path}", "not_found")
        if headers.get("Authorization") != f"Bearer {GOOD_KEY}":
            return error(401, "Invalid API Key", "invalid_api_key")
        try:
            body = json.loads(raw)
            ok = (isinstance(body.get("model"), str) and isinstance(body.get("messages"), list) and body["messages"]
                  and all(isinstance(m, dict) and isinstance(m.get("role"), str) and isinstance(m.get("content"), str) for m in body["messages"]))
        except ValueError:
            ok = False
        if not ok:
            return error(400, "'messages' must be a non-empty array of {role, content}")
        return self.script.pop(0) if self.script else error(500, "stand-in script is empty", "server_error")

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/v1"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
