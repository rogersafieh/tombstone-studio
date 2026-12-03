"""Stand-in for llama.cpp's llama-server, used by the integration tests.

Accepts the same command-line arguments, serves /health and a streaming
/v1/chat/completions (prompt_progress, content deltas, timings), and is steered by env vars:

FAKE_LLAMA_MODE   ok | slow | invalid | length | crash
FAKE_LLAMA_LOG    file that receives one JSON line per event (requests, aborts)
"""
from __future__ import annotations

import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODE = os.environ.get("FAKE_LLAMA_MODE", "ok")
LOG = os.environ.get("FAKE_LLAMA_LOG")
START = time.monotonic()

ANSWER = json.dumps(
    {
        "inscription": {
            "text": "الفاتحة\nالمرحوم محمد [؟]\nتوفي ١٤٠٠ هـ\n١٩٨٠ م",
            "state": "partially_legible",
        },
        "language": "arabic",
        "full_name": {"text": "محمد [؟]", "state": "partially_legible"},
        "dates": [
            {"role": "death", "calendar": "hijri", "text": "١٤٠٠ هـ", "state": "legible"},
            {"role": "death", "calendar": "gregorian", "text": "١٩٨٠ م", "state": "legible"},
        ],
    },
    ensure_ascii=False,
)


PLAIN_TEXT = "الفاتحة\nالمرحوم محمد\nتوفي ١٩٨٠"


def log(event: dict) -> None:
    if LOG:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")


def arg(name: str, default: str | None = None) -> str | None:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # keep test output quiet
        pass

    def do_GET(self):
        if self.path == "/health":
            ready = time.monotonic() - START > 0.3
            self.send_response(200 if ready else 503)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}' if ready else b'{"error":"Loading model"}')
        else:
            self.send_response(404)
            self.end_headers()

    def _send(self, obj: dict) -> None:
        self.wfile.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode())
        self.wfile.flush()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        content = next(m for m in body["messages"] if m["role"] == "user")["content"]
        log(
            {
                "event": "request",
                "has_image": content[0]["type"] == "image_url",
                "image_b64_len": len(content[0]["image_url"]["url"]),
                "thinking": body.get("chat_template_kwargs", {}).get("enable_thinking"),
                "schema": "json_schema" in body.get("response_format", {}),
                "temperature": body.get("temperature"),
                "prompt": content[1]["text"][:40],
            }
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            self._send({"prompt_progress": {"total": 900, "cache": 0, "processed": 0, "time_ms": 0}})
            if MODE == "slow":
                for _ in range(300):  # ~30 s unless the client disconnects
                    time.sleep(0.1)
                    self._send({"choices": [], "object": "chat.completion.chunk"})
            self._send({"prompt_progress": {"total": 900, "cache": 0, "processed": 900, "time_ms": 50}})
            text = "this is not JSON at all" if MODE == "invalid" else ANSWER
            if "response_format" not in body:  # plain OCR model: transcription as text
                text = PLAIN_TEXT
            step = 7
            for i in range(0, len(text), step):
                self._send({"choices": [{"delta": {"content": text[i : i + step]}, "finish_reason": None}]})
            finish = "length" if MODE == "length" else "stop"
            self._send(
                {
                    "choices": [{"delta": {}, "finish_reason": finish}],
                    "timings": {
                        "prompt_n": 900, "prompt_ms": 50.0, "prompt_per_second": 18000.0,
                        "predicted_n": 40, "predicted_ms": 20.0, "predicted_per_second": 2000.0,
                    },
                }
            )
            self.wfile.write(b"data: [DONE]\n\n")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            log({"event": "client_disconnected"})


def main() -> None:
    for flag in ("-m", "--mmproj"):
        path = arg(flag)
        if not path or not os.path.isfile(path):
            print(f"error: failed to load model '{path}'", flush=True)
            sys.exit(1)
    if MODE == "crash":
        print("ggml_backend_cpu_buffer_type_alloc_buffer: failed to allocate buffer", flush=True)
        sys.exit(1)
    log({"event": "start", "args": sys.argv[1:]})
    print("main: server is listening", flush=True)
    ThreadingHTTPServer(("127.0.0.1", int(arg("--port", "0"))), Handler).serve_forever()


if __name__ == "__main__":
    main()
