"""Minimal mock NVIDIA NIM endpoint for local integration tests.

Implements the OpenAI-compatible surface SARA uses:

  GET  /v1/models              (Bearer auth)
  POST /v1/chat/completions    (Bearer auth, SSE streaming)

Test-only control endpoints:
  GET  /_control/state
  POST /_control/models        {"models": ["vendor/model-a", ...]}

Run: python scripts/mock_nvidia_server.py --port 18555 --key nvapi-mock-key
"""

from __future__ import annotations

import argparse
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

STATE: Dict[str, Any] = {
    "models": [
        "meta/llama-3.1-8b-instruct",
        "nvidia/nemotron-4-340b-instruct",
        "moonshotai/kimi-k2-instruct",
    ],
    "last_model": None,
    "last_auth_ok": False,
    "requests": 0,
}
API_KEY = "nvapi-mock-key"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        print(f"mock-nim {self.address_string()} {format % args}", flush=True)

    def _json(self, status: int, payload: Dict[str, Any]) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        ok = self.headers.get("Authorization") == f"Bearer {API_KEY}"
        STATE["last_auth_ok"] = ok
        return ok

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/_control/state":
            self._json(200, STATE)
            return
        if self.path != "/v1/models":
            self._json(404, {"error": {"message": "not found"}})
            return
        if not self._authorized():
            self._json(401, {"error": {"message": "invalid api key"}})
            return
        STATE["requests"] += 1
        self._json(
            200,
            {
                "object": "list",
                "data": [
                    {
                        "id": model,
                        "object": "model",
                        "created": 1700000000,
                        "owned_by": "system",
                    }
                    for model in STATE["models"]
                ],
            },
        )

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            self._json(400, {"error": {"message": "invalid json"}})
            return

        if self.path == "/_control/models":
            models = payload.get("models")
            if not isinstance(models, list):
                self._json(400, {"error": {"message": "models must be a list"}})
                return
            STATE["models"] = [str(model) for model in models]
            self._json(200, {"models": STATE["models"]})
            return

        if self.path != "/v1/chat/completions":
            self._json(404, {"error": {"message": "not found"}})
            return
        if not self._authorized():
            self._json(401, {"error": {"message": "invalid api key"}})
            return

        model = str(payload.get("model") or "")
        STATE["last_model"] = model
        STATE["requests"] += 1

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        for text in ["NVIDIA", " MOCK", f" {model}", " reply."]:
            chunk = {
                "id": "mock-completion",
                "object": "chat.completion.chunk",
                "model": model,
                "choices": [
                    {"index": 0, "delta": {"content": text}, "finish_reason": None}
                ],
            }
            self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.flush()
            time.sleep(0.02)

        final = {
            "id": "mock-completion",
            "object": "chat.completion.chunk",
            "model": model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 9, "completion_tokens": 6, "total_tokens": 15},
        }
        self.wfile.write(f"data: {json.dumps(final)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.flush()


def main() -> None:
    global API_KEY
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18555)
    parser.add_argument("--key", default="nvapi-mock-key")
    args = parser.parse_args()
    API_KEY = args.key
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"mock NVIDIA NIM listening on http://{args.host}:{args.port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
